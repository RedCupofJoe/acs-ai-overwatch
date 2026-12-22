# shellcheck shell=bash
# Readiness gates and known-stall repairs for the lab installer.
#
# Every failure mode encoded here is one that is already written down in
# docs/argocd-gitops.md as something a human fixes by hand. The point of this
# file is that nobody has to read that document during an install.
#
# Kept to bash 3.2 syntax: no associative arrays, no mapfile, no ${var^^}.

CONVERGE_DRY_RUN="${CONVERGE_DRY_RUN:-false}"
CONVERGE_FAILED=0

# ---------------------------------------------------------------- output ---

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_DIM=$'\033[2m'; C_RED=$'\033[31m'; C_GREEN=$'\033[32m'
  C_YELLOW=$'\033[33m'; C_BOLD=$'\033[1m'; C_OFF=$'\033[0m'
else
  C_DIM=''; C_RED=''; C_GREEN=''; C_YELLOW=''; C_BOLD=''; C_OFF=''
fi

log_stage() { printf '\n%s==> %s%s\n' "${C_BOLD}" "$*" "${C_OFF}"; }
log_ok() { printf '    %sok%s   %s\n' "${C_GREEN}" "${C_OFF}" "$*"; }
log_warn() { printf '    %swarn%s %s\n' "${C_YELLOW}" "${C_OFF}" "$*"; }
log_err() { printf '    %sFAIL%s %s\n' "${C_RED}" "${C_OFF}" "$*" >&2; }
log_info() { printf '    %s%s%s\n' "${C_DIM}" "$*" "${C_OFF}"; }

# A hint is the command a human would run next. Printing it on failure is the
# difference between "it broke" and "here is where to look".
log_hint() {
  [ -n "${1:-}" ] || return 0
  printf '    %shint: %s%s\n' "${C_DIM}" "$*" "${C_OFF}" >&2
}

run_cmd() {
  if [ "${CONVERGE_DRY_RUN}" = true ]; then
    log_info "dry-run: $*"
    return 0
  fi
  "$@"
}

# ------------------------------------------------------------- the waiter ---

# wait_until <label> <timeout_sec> <hint> <cmd...>
#
# Polls cmd until it exits 0. Prints a single updating line so a 20 minute
# wait does not scroll the terminal. Returns 1 on timeout.
wait_until() {
  label="$1"; timeout="$2"; hint="$3"; shift 3
  if [ "${CONVERGE_DRY_RUN}" = true ]; then
    log_info "dry-run: would wait for ${label}"
    return 0
  fi
  start=$(date +%s)
  interval=5
  while :; do
    if "$@" >/dev/null 2>&1; then
      elapsed=$(( $(date +%s) - start ))
      [ -t 1 ] && printf '\r\033[K'
      log_ok "${label} (${elapsed}s)"
      return 0
    fi
    elapsed=$(( $(date +%s) - start ))
    if [ "${elapsed}" -ge "${timeout}" ]; then
      [ -t 1 ] && printf '\r\033[K'
      log_err "${label}: still not ready after ${timeout}s"
      log_hint "${hint}"
      CONVERGE_FAILED=$(( CONVERGE_FAILED + 1 ))
      return 1
    fi
    if [ -t 1 ]; then
      printf '\r\033[K    %swaiting%s %s (%ss/%ss)' \
        "${C_DIM}" "${C_OFF}" "${label}" "${elapsed}" "${timeout}"
    elif [ $(( elapsed % 60 )) -lt "${interval}" ] && [ "${elapsed}" -gt 0 ]; then
      log_info "still waiting for ${label} (${elapsed}s)"
    fi
    sleep "${interval}"
  done
}

# ------------------------------------------------------------ predicates ---

crd_established() {
  oc get crd "$1" -o jsonpath='{.status.conditions[?(@.type=="Established")].status}' 2>/dev/null \
    | grep -q True
}

# OLM names the CSV <package>.vX.Y.Z, so match on the Subscription's resolved
# installedCSV rather than guessing the version.
csv_succeeded() {
  ns="$1"; sub="$2"
  csv="$(oc get subscription "${sub}" -n "${ns}" -o jsonpath='{.status.installedCSV}' 2>/dev/null)"
  [ -n "${csv}" ] || return 1
  phase="$(oc get csv "${csv}" -n "${ns}" -o jsonpath='{.status.phase}' 2>/dev/null)"
  [ "${phase}" = "Succeeded" ]
}

subscription_wedged() {
  ns="$1"; sub="$2"
  oc get subscription "${sub}" -n "${ns}" \
    -o jsonpath='{.status.conditions[?(@.type=="ResolutionFailed")].status}' 2>/dev/null \
    | grep -q True
}

app_synced() {
  phase="$(oc get application "$1" -n openshift-gitops -o jsonpath='{.status.sync.status}' 2>/dev/null)"
  [ "${phase}" = "Synced" ]
}

app_healthy() {
  health="$(oc get application "$1" -n openshift-gitops -o jsonpath='{.status.health.status}' 2>/dev/null)"
  [ "${health}" = "Healthy" ]
}

imagestream_tagged() {
  oc get imagestream "$1" -n "${BUILDER_NS:-acs-agent-builder}" \
    -o jsonpath='{.status.tags[?(@.tag=="latest")].tag}' 2>/dev/null | grep -q latest
}

job_succeeded() {
  n="$(oc get job "$2" -n "$1" -o jsonpath='{.status.succeeded}' 2>/dev/null)"
  [ -n "${n}" ] && [ "${n}" -ge 1 ] 2>/dev/null
}

deployment_available() {
  oc get deployment "$2" -n "$1" \
    -o jsonpath='{.status.conditions[?(@.type=="Available")].status}' 2>/dev/null | grep -q True
}

gpu_nodes_ready() {
  want="${1:-1}"
  have="$(oc get nodes -l node-role.kubernetes.io/gpu \
    -o jsonpath='{range .items[*]}{.status.conditions[?(@.type=="Ready")].status}{"\n"}{end}' 2>/dev/null \
    | grep -c True)"
  [ -z "${have}" ] && have=0
  [ "${have}" -ge "${want}" ]
}

# NFD has to label the node before the GPU operator will place its driver pods.
gpu_nodes_labelled() {
  oc get nodes -l feature.node.kubernetes.io/pci-10de.present=true \
    -o name 2>/dev/null | grep -q node
}

gpu_capacity_present() {
  oc get nodes -o jsonpath='{range .items[*]}{.status.allocatable.nvidia\.com/gpu}{"\n"}{end}' 2>/dev/null \
    | grep -qE '^[1-9]'
}

dsc_ready() {
  phase="$(oc get datasciencecluster "${1:-default-dsc}" \
    -o jsonpath='{.status.phase}' 2>/dev/null)"
  [ "${phase}" = "Ready" ] && return 0
  # Older operator builds report through conditions instead of phase.
  oc get datasciencecluster "${1:-default-dsc}" \
    -o jsonpath='{.status.conditions[?(@.type=="Available")].status}' 2>/dev/null | grep -q True
}

# --------------------------------------------------------------- repairs ---

# "Pipelines or Quay ConstraintsNotSatisfiable" in docs/argocd-gitops.md.
# A console-installed Subscription for the same package leaves an unreferenced
# CSV and OLM refuses to resolve either one. The chart's Subscription wins.
repair_duplicate_pipelines_subscription() {
  keep="openshift-pipelines-operator"
  found=0
  for sub in $(oc get subscription -n openshift-operators \
      -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.spec.name}{"\n"}{end}' 2>/dev/null \
      | awk '$2=="openshift-pipelines-operator-rh" {print $1}'); do
    [ "${sub}" = "${keep}" ] && continue
    log_warn "removing duplicate Pipelines Subscription ${sub} (keeping ${keep})"
    run_cmd oc delete subscription "${sub}" -n openshift-operators --wait=false
    found=1
  done
  [ "${found}" -eq 1 ] && log_info "re-resolving Pipelines; this can take a minute"
  return 0
}

# A Subscription stuck on ResolutionFailed never recovers on its own once the
# conflicting CSV is gone. Deleting it lets Argo CD recreate it cleanly.
repair_wedged_subscription() {
  ns="$1"; sub="$2"
  subscription_wedged "${ns}" "${sub}" || return 0
  log_warn "${sub} in ${ns} is ResolutionFailed; deleting so Argo CD recreates it"
  run_cmd oc delete subscription "${sub}" -n "${ns}" --wait=false
  for csv in $(oc get csv -n "${ns}" -o name 2>/dev/null | grep -i "${sub}" || true); do
    run_cmd oc delete "${csv}" -n "${ns}" --wait=false
  done
}

# Argo CD caches the rendered manifests. After a CRD appears, the app has to be
# told to re-render or the CRD-gated objects stay missing until the next poll.
refresh_app() {
  run_cmd oc annotate application "$1" -n openshift-gitops \
    argocd.argoproj.io/refresh=hard --overwrite >/dev/null 2>&1 || true
}

refresh_all_apps() {
  for app in $(oc get application -n openshift-gitops -o name 2>/dev/null \
      | sed 's|.*/||' | grep '^acs-ai-overwatch'); do
    refresh_app "${app}"
  done
  log_info "hard-refreshed all acs-ai-overwatch Applications"
}

# Sync an Application and wait, refreshing on the way. Argo's auto-sync can sit
# behind a failed earlier attempt, so a nudge plus patience beats either alone.
converge_app() {
  app="$1"; timeout="${2:-900}"
  refresh_app "${app}"
  wait_until "Application ${app} Synced" "${timeout}" \
    "oc get application ${app} -n openshift-gitops -o yaml | less" \
    app_synced "${app}"
}
