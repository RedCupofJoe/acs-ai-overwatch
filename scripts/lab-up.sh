#!/usr/bin/env bash
# Bring the lab up to the point where you choose Path A or Path B.
#
#   make lab
#   ./scripts/lab-up.sh
#
# Everything this script does, a person was previously doing by hand while
# reading docs/argocd-gitops.md. It is safe to re-run: every stage is
# idempotent and re-entrant, so if a stage times out you can fix the cause and
# run it again without unpicking anything.
#
# It deliberately stops before the path choice. Path A and Path B diverge at
# the first Application set, and that is your decision, not the installer's.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/converge.sh
. "${REPO_ROOT}/scripts/lib/converge.sh"
# shellcheck source=cluster-admin/lib/common.sh
. "${REPO_ROOT}/scripts/cluster-admin/lib/common.sh"

GITOPS_NS="openshift-gitops"
BUILDER_NS="acs-agent-builder"
PLATFORM_KUSTOMIZE="gitops/argocd/overlays/demo-wrong/platform"
DSC_NAME="default-dsc"

# Images the platform itself needs before either path is chosen. The agent
# images for each path are built by that path, not here.
PLATFORM_IMAGES="acs-investigator acs-agent-builder overwatch-console predictive-mcp ai-blurb"

STAGES="preflight cluster-admin cluster-values platform-prep argo-apps converge rhoai images"

ONLY=""
FROM=""
SKIP_GPU=false
SKIP_IMAGES=false
GPU_NODE_COUNT=1
TIMEOUT_SCALE=1

usage() {
  cat <<'EOF'
Usage: scripts/lab-up.sh [options]

Converges the cluster to "ready to choose a path": cluster-admin bootstrap,
per-cluster values, GPU capacity, the platform Argo CD Applications, OpenShift
AI, and the platform container images.

Options:
  --only <stage>        Run one stage and stop
  --from <stage>        Start at this stage and run the rest
  --skip-gpu            Do not create a GPU MachineSet; require existing GPU nodes
  --skip-images         Do not start builds; only report which tags are missing
  --gpu-nodes <n>       GPU nodes to wait for (default 1)
  --timeout-scale <n>   Multiply every timeout, for a slow or busy cluster
  --dry-run             Print what would change; make no cluster writes
  -h, --help            This text

Stages, in order:
  preflight       Tooling, login, cluster-admin, storage, and git revision checks
  cluster-admin   AppProject, controller RBAC and memory, PVC health, Argo UI
  cluster-values  Regenerate values-cluster.yaml for this cluster's apps domain
  platform-prep   GPU MachineSet, NFD, GPU operator; wait for schedulable GPUs
  argo-apps       Apply the platform Applications shared by both paths
  converge        Wait on operators and CRDs, repair known stalls, refresh, sync
  rhoai           Drive OpenShift AI 3.5 to Ready and confirm the gateway
  images          Build the platform images and verify each :latest tag

Re-running is safe. --only converge is the one to reach for when a sync stalls.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --only) ONLY="$2"; shift 2 ;;
    --from) FROM="$2"; shift 2 ;;
    --skip-gpu) SKIP_GPU=true; shift ;;
    --skip-images) SKIP_IMAGES=true; shift ;;
    --gpu-nodes) GPU_NODE_COUNT="$2"; shift 2 ;;
    --timeout-scale) TIMEOUT_SCALE="$2"; shift 2 ;;
    --dry-run) CONVERGE_DRY_RUN=true; export CONVERGE_DRY_RUN; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

export BUILDER_NS

# Scale a timeout. A busy or small cluster needs more patience, not a rewrite.
t() { echo $(( $1 * TIMEOUT_SCALE )); }

should_run() {
  stage="$1"
  if [ -n "${ONLY}" ]; then [ "${ONLY}" = "${stage}" ]; return; fi
  if [ -n "${FROM}" ]; then
    seen=0
    for s in ${STAGES}; do
      [ "${s}" = "${FROM}" ] && seen=1
      [ "${s}" = "${stage}" ] && { [ "${seen}" -eq 1 ]; return; }
    done
    return 1
  fi
  return 0
}

# ============================================================== preflight ===

stage_preflight() {
  log_stage "preflight"
  ok=1

  for tool in oc helm git python3; do
    if command -v "${tool}" >/dev/null 2>&1; then
      log_ok "${tool} on PATH"
    else
      log_err "${tool} is not on PATH"; ok=0
    fi
  done

  if ! oc whoami >/dev/null 2>&1; then
    log_err "not logged in"; log_hint "oc login https://api.<cluster>:6443"
    return 1
  fi
  log_ok "logged in as $(oc whoami)"

  if cluster_admin_require_cluster_admin >/dev/null 2>&1; then
    log_ok "cluster-admin"
  else
    log_err "cluster-admin is required"; ok=0
  fi

  version="$(oc get clusterversion version -o jsonpath='{.status.desired.version}' 2>/dev/null)"
  [ -n "${version}" ] && log_ok "OpenShift ${version}"

  apps_domain="$(oc get ingresses.config.openshift.io cluster -o jsonpath='{.spec.domain}' 2>/dev/null)"
  if [ -n "${apps_domain}" ]; then
    log_ok "apps domain ${apps_domain}"
  else
    log_err "cannot read the cluster ingress domain"; ok=0
  fi

  sc="$(oc get storageclass -o jsonpath='{range .items[?(@.metadata.annotations.storageclass\.kubernetes\.io/is-default-class=="true")]}{.metadata.name}{"\n"}{end}' 2>/dev/null | head -1)"
  if [ -n "${sc}" ]; then
    log_ok "default StorageClass ${sc}"
  else
    log_warn "no default StorageClass; charts fall back to gp3-csi"
  fi

  if oc get namespace "${GITOPS_NS}" >/dev/null 2>&1; then
    log_ok "OpenShift GitOps present"
  else
    log_err "namespace ${GITOPS_NS} is missing; install the OpenShift GitOps operator first"
    ok=0
  fi

  # Argo CD syncs the pushed git revision, not this working tree. A local-only
  # fix looks applied here and is simply absent on the cluster, which is one of
  # the slowest failures to diagnose.
  repo_url="$(git -C "${REPO_ROOT}" remote get-url origin 2>/dev/null)"
  app_url="$(grep -h 'repoURL:' "${REPO_ROOT}/${PLATFORM_KUSTOMIZE}/application.yaml" 2>/dev/null | head -1 | awk '{print $2}')"
  if [ -n "${repo_url}" ] && [ -n "${app_url}" ]; then
    norm_repo="$(echo "${repo_url}" | sed -e 's|\.git$||' -e 's|^git@github.com:|https://github.com/|')"
    norm_app="$(echo "${app_url}" | sed -e 's|\.git$||')"
    if [ "${norm_repo}" = "${norm_app}" ]; then
      log_ok "Application repoURL matches origin"
    else
      log_err "Application repoURL is ${app_url} but origin is ${repo_url}"
      log_hint "grep -rl 'repoURL' gitops/argocd | xargs sed -i '' 's|${app_url}|${repo_url}|g'"
      ok=0
    fi
  fi

  if [ -n "$(git -C "${REPO_ROOT}" status --porcelain 2>/dev/null)" ]; then
    log_warn "working tree is dirty; Argo CD will sync the pushed revision, not these files"
  fi
  branch="$(git -C "${REPO_ROOT}" rev-parse --abbrev-ref HEAD 2>/dev/null)"
  if [ -n "${branch}" ] && git -C "${REPO_ROOT}" rev-parse "origin/${branch}" >/dev/null 2>&1; then
    ahead="$(git -C "${REPO_ROOT}" rev-list --count "origin/${branch}..HEAD" 2>/dev/null)"
    if [ "${ahead:-0}" -gt 0 ]; then
      log_warn "${ahead} commit(s) not pushed; Argo CD cannot see them"
      log_hint "git push origin ${branch}"
    else
      log_ok "branch ${branch} is pushed"
    fi
  fi

  [ "${ok}" -eq 1 ] || return 1
  return 0
}

# ========================================================== cluster-admin ===

stage_cluster_admin() {
  log_stage "cluster-admin bootstrap"
  # install-pre-gitops.sh is already idempotent and owns the four Argo CD
  # repairs: controller memory, PVC health, UI RBAC, and cluster-scoped RBAC.
  if [ "${CONVERGE_DRY_RUN}" = true ]; then
    log_info "dry-run: would run scripts/cluster-admin/install-pre-gitops.sh"
    return 0
  fi
  if "${REPO_ROOT}/scripts/cluster-admin/install-pre-gitops.sh" >/tmp/lab-pre-gitops.log 2>&1; then
    log_ok "AppProject, RBAC, controller memory, PVC health, namespaces, discovery"
  else
    log_err "install-pre-gitops.sh failed"
    log_hint "tail -40 /tmp/lab-pre-gitops.log"
    return 1
  fi

  wait_until "Argo CD application controller restarted at the new memory limit" "$(t 300)" \
    "oc get pod -n ${GITOPS_NS} -l app.kubernetes.io/name=openshift-gitops-application-controller" \
    oc rollout status statefulset/openshift-gitops-application-controller \
      -n "${GITOPS_NS}" --timeout=10s
  return 0
}

# ========================================================= cluster-values ===

stage_cluster_values() {
  log_stage "per-cluster values"
  values_file="${REPO_ROOT}/gitops/helm/acs-ai-overwatch/values-cluster.yaml"
  apps_domain="$(oc get ingresses.config.openshift.io cluster -o jsonpath='{.spec.domain}' 2>/dev/null)"

  # A values-cluster.yaml left over from a previous sandbox publishes Routes on
  # a hostname that no longer resolves. That is the Mattermost NXDOMAIN.
  if [ -f "${values_file}" ] && grep -q "${apps_domain}" "${values_file}" 2>/dev/null; then
    log_ok "values-cluster.yaml already targets ${apps_domain}"
    return 0
  fi

  if [ -f "${values_file}" ]; then
    stale="$(grep -m1 'appsDomain:' "${values_file}" | awk '{print $2}')"
    log_warn "values-cluster.yaml targets ${stale:-an unknown domain}; regenerating"
  fi

  if [ "${CONVERGE_DRY_RUN}" = true ]; then
    log_info "dry-run: would run scripts/discover-cluster-values.sh"
    return 0
  fi
  if "${REPO_ROOT}/scripts/discover-cluster-values.sh" >/tmp/lab-values.log 2>&1; then
    log_ok "regenerated values-cluster.yaml for ${apps_domain}"
  else
    log_err "discover-cluster-values.sh failed"
    log_hint "tail -40 /tmp/lab-values.log"
    return 1
  fi

  # Argo CD reads this file from git, so an uncommitted regeneration changes
  # nothing on the cluster. Say so rather than letting it fail 20 minutes later.
  if [ -n "$(git -C "${REPO_ROOT}" status --porcelain -- "${values_file}" 2>/dev/null)" ]; then
    log_warn "values-cluster.yaml changed and is not committed"
    log_hint "git add ${values_file#"${REPO_ROOT}/"} && git commit -m 'Cluster values' && git push"
  fi
  return 0
}

# ========================================================== platform-prep ===

stage_platform_prep() {
  log_stage "GPU capacity and platform prep"

  if gpu_capacity_present; then
    log_ok "GPU capacity already schedulable"
    return 0
  fi

  if [ "${SKIP_GPU}" = true ]; then
    log_err "no schedulable GPU capacity and --skip-gpu was given"
    log_hint "oc get nodes -L node-role.kubernetes.io/gpu"
    return 1
  fi

  if [ "${CONVERGE_DRY_RUN}" = true ]; then
    log_info "dry-run: would run scripts/cluster-admin/05-apply-platform-prep.sh"
    return 0
  fi
  log_info "applying GPU MachineSet, NFD, and the GPU operator"
  if ! "${REPO_ROOT}/scripts/cluster-admin/05-apply-platform-prep.sh" --skip-wait \
      >/tmp/lab-platform-prep.log 2>&1; then
    log_err "05-apply-platform-prep.sh failed"
    log_hint "tail -40 /tmp/lab-platform-prep.log"
    return 1
  fi
  log_ok "platform prep applied"

  # An AWS GPU instance takes several minutes to join, and NFD has to label it
  # before the GPU operator will place a driver pod on it.
  wait_until "${GPU_NODE_COUNT} GPU node(s) Ready" "$(t 1800)" \
    "oc get machines -n openshift-machine-api | grep gpu" \
    gpu_nodes_ready "${GPU_NODE_COUNT}" || return 1

  wait_until "NFD labelled the GPU node" "$(t 900)" \
    "oc get nodes -L feature.node.kubernetes.io/pci-10de.present" \
    gpu_nodes_labelled || return 1

  wait_until "nvidia.com/gpu allocatable" "$(t 1800)" \
    "oc get pods -n nvidia-gpu-operator" \
    gpu_capacity_present || return 1
  return 0
}

# ============================================================== argo-apps ===

stage_argo_apps() {
  log_stage "platform Applications"
  # Shared by Path A and Path B: bootstrap, discovery, the main chart, and
  # observability. Neither path's agents are in here.
  if [ "${CONVERGE_DRY_RUN}" = true ]; then
    log_info "dry-run: would apply ${PLATFORM_KUSTOMIZE}"
  else
    if oc apply -k "${REPO_ROOT}/${PLATFORM_KUSTOMIZE}" >/dev/null; then
      log_ok "applied bootstrap, discovery, platform, observability"
    else
      log_err "could not apply ${PLATFORM_KUSTOMIZE}"
      return 1
    fi
  fi

  wait_until "Applications registered" "$(t 300)" \
    "oc get application -n ${GITOPS_NS}" \
    oc get application acs-ai-overwatch -n "${GITOPS_NS}" || return 1
  return 0
}

# =============================================================== converge ===

stage_converge() {
  log_stage "converge: operators, CRDs, and the Applications"

  converge_app acs-ai-overwatch-gitops-bootstrap "$(t 600)"

  wait_until "cluster ConfigMap published" "$(t 900)" \
    "oc get cm -n acs-ai-overwatch-system acs-ai-overwatch-cluster-config -o yaml" \
    oc get cm acs-ai-overwatch-cluster-config -n acs-ai-overwatch-system

  # One OperatorGroup per namespace or the CSV fails TooManyOperatorGroups.
  cluster_admin_ensure_single_operatorgroup redhat-ods-operator redhat-ods-operator
  repair_duplicate_pipelines_subscription

  log_info "waiting for operator CSVs; this is the long part of a first install"
  converge_operator openshift-operators openshift-pipelines-operator "Pipelines"
  converge_operator openshift-operators servicemeshoperator3 "Service Mesh 3"
  converge_operator rhacs-operator rhacs-operator "Advanced Cluster Security"
  converge_operator redhat-ods-operator rhods-operator "OpenShift AI"
  converge_operator openshift-operators quay-operator "Quay"

  # values-poc.yaml sets waitForCrds=false, so CRD-backed objects render before
  # their operators exist and the first sync attempt fails them. Once the CRDs
  # are Established a hard refresh re-renders and they apply cleanly.
  for crd in \
    pipelines.tekton.dev \
    tasks.tekton.dev \
    centrals.platform.stackrox.io \
    securitypolicies.config.stackrox.io \
    quayregistries.quay.redhat.com \
    datascienceclusters.datasciencecluster.opendatahub.io
  do
    wait_until "CRD ${crd}" "$(t 900)" "oc get crd ${crd}" crd_established "${crd}"
  done

  refresh_all_apps
  sleep 10

  converge_app acs-ai-overwatch-cluster-discovery "$(t 600)"
  converge_app acs-ai-overwatch "$(t 1800)"
  converge_app acs-ai-overwatch-observability "$(t 1200)"

  wait_until "RHACS Central" "$(t 1800)" \
    "oc get central -n stackrox; oc get pods -n stackrox" \
    deployment_available stackrox central

  wait_until "Mattermost" "$(t 900)" \
    "oc get pods -n monitoring -l app.kubernetes.io/name=mattermost" \
    deployment_available monitoring mattermost

  stage_mattermost_webhook
  return 0
}

converge_operator() {
  ns="$1"; sub="$2"; label="$3"
  repair_wedged_subscription "${ns}" "${sub}"
  before="${CONVERGE_FAILED}"
  if ! wait_until "${label} CSV Succeeded" "$(t 1200)" \
      "oc get sub ${sub} -n ${ns} -o yaml; oc get csv -n ${ns}" \
      csv_succeeded "${ns}" "${sub}"; then
    # One retry after clearing a wedged resolution; OLM will not retry alone.
    repair_wedged_subscription "${ns}" "${sub}"
    if wait_until "${label} CSV Succeeded (retry)" "$(t 900)" \
        "oc get csv -n ${ns}" csv_succeeded "${ns}" "${sub}"; then
      # The retry worked, so the first timeout was not a real failure.
      CONVERGE_FAILED="${before}"
    fi
  fi
}

# The bootstrap Job writes the webhook URL from the site URL. If the Route host
# changed, that URL points at a dead name and no ACS alert ever reaches Town
# Square. Restarting the two consumers is what repairs it.
stage_mattermost_webhook() {
  route_host="$(oc get route mattermost -n monitoring -o jsonpath='{.spec.host}' 2>/dev/null)"
  [ -n "${route_host}" ] || { log_warn "Mattermost Route not created yet"; return 0; }
  apps_domain="$(oc get ingresses.config.openshift.io cluster -o jsonpath='{.spec.domain}' 2>/dev/null)"
  case "${route_host}" in
    *"${apps_domain}")
      log_ok "Mattermost Route ${route_host}" ;;
    *)
      log_warn "Mattermost Route ${route_host} is not under ${apps_domain}"
      log_hint "regenerate values-cluster.yaml, commit, push, then --only converge"
      return 0 ;;
  esac

  wait_until "Mattermost bootstrap Job" "$(t 900)" \
    "oc logs job/mattermost-bootstrap -n monitoring" \
    job_succeeded monitoring mattermost-bootstrap

  webhook="$(oc get cm mattermost-acs-integration -n monitoring \
    -o jsonpath='{.data.ACS_INCOMING_WEBHOOK_URL}' 2>/dev/null)"
  case "${webhook}" in
    *"${apps_domain}"*) log_ok "ACS webhook points at this cluster" ;;
    "") log_warn "ACS webhook ConfigMap not written yet" ;;
    *)
      log_warn "ACS webhook has a stale host; restarting the bridge"
      run_cmd oc rollout restart deploy/mattermost -n monitoring >/dev/null 2>&1 || true
      run_cmd oc rollout restart deploy/acs-mattermost-bridge -n monitoring >/dev/null 2>&1 || true
      ;;
  esac
  return 0
}

# ================================================================== rhoai ===

stage_rhoai() {
  log_stage "OpenShift AI 3.5"

  wait_until "DataScienceCluster ${DSC_NAME} exists" "$(t 900)" \
    "oc get dsc; oc get csv -n redhat-ods-operator" \
    oc get datasciencecluster "${DSC_NAME}" || {
      log_hint "refresh the main Application once the rhods-operator CSV is Succeeded"
      return 1
    }

  wait_until "DataScienceCluster Ready" "$(t 2400)" \
    "oc get dsc ${DSC_NAME} -o yaml | sed -n '/status:/,\$p'" \
    dsc_ready "${DSC_NAME}" || return 1

  # The 3.5 inference path is a Gateway, not a Route. If the class is missing,
  # every LLMInferenceService stays unreachable while looking healthy.
  if oc get gatewayclass data-science-gateway-class >/dev/null 2>&1; then
    log_ok "data-science-gateway-class present"
  else
    log_warn "GatewayClass data-science-gateway-class not found"
    log_hint "oc get gatewayclass; check the DSC kserve component"
  fi

  if oc get gateway openshift-ai-inference -n openshift-ingress >/dev/null 2>&1; then
    wait_until "inference Gateway programmed" "$(t 900)" \
      "oc get gateway openshift-ai-inference -n openshift-ingress -o yaml" \
      sh -c 'oc get gateway openshift-ai-inference -n openshift-ingress -o jsonpath="{.status.conditions[?(@.type==\"Programmed\")].status}" 2>/dev/null | grep -q True'
  fi

  for svc in $(oc get llminferenceservice -A -o jsonpath='{range .items[*]}{.metadata.namespace}/{.metadata.name}{"\n"}{end}' 2>/dev/null); do
    log_info "LLMInferenceService ${svc}"
  done
  return 0
}

# ================================================================= images ===

stage_images() {
  log_stage "platform images"

  if ! oc get namespace "${BUILDER_NS}" >/dev/null 2>&1; then
    log_err "namespace ${BUILDER_NS} does not exist yet"
    return 1
  fi

  missing=""
  for image in ${PLATFORM_IMAGES}; do
    if imagestream_tagged "${image}"; then
      log_ok "${image}:latest"
    else
      missing="${missing} ${image}"
    fi
  done

  [ -z "${missing}" ] && return 0

  if [ "${SKIP_IMAGES}" = true ]; then
    log_warn "missing tags:${missing}"
    for image in ${missing}; do
      log_info "oc start-build ${image} --from-dir=. --follow -n ${BUILDER_NS}"
    done
    return 0
  fi

  # The BuildConfig ConfigChange trigger only fires on creation, so a chart
  # revision that updated an existing BuildConfig leaves the ImageStream empty.
  # That empty stream is the ErrImagePull / "manifest unknown" on the agent pod.
  for image in ${missing}; do
    if ! oc get buildconfig "${image}" -n "${BUILDER_NS}" >/dev/null 2>&1; then
      log_warn "no BuildConfig ${image}; the platform Application may not have synced it"
      continue
    fi
    log_info "building ${image}"
    run_cmd oc start-build "${image}" --from-dir="${REPO_ROOT}" \
      -n "${BUILDER_NS}" >/dev/null 2>&1 || log_warn "could not start build ${image}"
  done

  for image in ${missing}; do
    wait_until "${image}:latest" "$(t 1800)" \
      "oc logs -f bc/${image} -n ${BUILDER_NS}" \
      imagestream_tagged "${image}"
  done
  return 0
}

# ================================================================== drive ===

main() {
  printf '%sacs-ai-overwatch lab installer%s\n' "${C_BOLD}" "${C_OFF}"
  [ "${CONVERGE_DRY_RUN}" = true ] && log_info "dry run: no cluster writes"

  for stage in ${STAGES}; do
    should_run "${stage}" || continue
    case "${stage}" in
      preflight) stage_preflight ;;
      cluster-admin) stage_cluster_admin ;;
      cluster-values) stage_cluster_values ;;
      platform-prep) stage_platform_prep ;;
      argo-apps) stage_argo_apps ;;
      converge) stage_converge ;;
      rhoai) stage_rhoai ;;
      images) stage_images ;;
    esac || {
      printf '\n%sStopped in stage: %s%s\n' "${C_RED}" "${stage}" "${C_OFF}" >&2
      printf 'Fix the cause above, then: ./scripts/lab-up.sh --from %s\n' "${stage}" >&2
      exit 1
    }
  done

  if [ "${CONVERGE_FAILED}" -gt 0 ]; then
    printf '\n%s%s gate(s) timed out.%s Re-run ./scripts/lab-up.sh --only converge\n' \
      "${C_YELLOW}" "${CONVERGE_FAILED}" "${C_OFF}"
    exit 1
  fi

  [ -n "${ONLY}" ] && exit 0

  console="$(oc whoami --show-console 2>/dev/null)"
  argo="$(oc get route openshift-gitops-server -n "${GITOPS_NS}" -o jsonpath='https://{.spec.host}' 2>/dev/null)"
  mm="$(oc get route mattermost -n monitoring -o jsonpath='https://{.spec.host}' 2>/dev/null)"

  cat <<EOF

${C_GREEN}${C_BOLD}READY.${C_OFF} The platform is converged. Choose a path:

  ${C_BOLD}Path A${C_OFF}  actual deployment, no shadow agents
          oc apply -k gitops/argocd/

  ${C_BOLD}Path B${C_OFF}  live demo, starts with Hank, Rosey, and Sam in monitor mode
          oc apply -k gitops/argocd/overlays/demo-wrong
          # then, once the violations are on screen:
          oc apply -k gitops/argocd/overlays/demo-trust
          ./scripts/demo/identify-terminate-rebuild.sh

  Console     ${console}
  Argo CD     ${argo}
  Mattermost  ${mm}

Path C, the week-long probe, runs after either path. See README.md.
EOF
}

main
