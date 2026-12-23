#!/usr/bin/env bash
# Path D depends on a predictive model. This is the gate that enforces it.
#
#   scripts/demo/path-d-preflight.sh
#
# Path D's claim is that a live external attack is being correlated against a
# week of accumulated evidence. Without a model there is no week and no
# correlation — the demo would reduce to "ACS killed a pod", which Path B
# already shows. So this refuses to pass rather than letting Path D run
# hollow.
#
# Two sources are accepted:
#   acs-week             this cluster ran Path C and earned the model
#   acs-week-reference   the committed artifact, imported with
#                        scripts/demo/import-predictive-model.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=../lib/converge.sh
. "${ROOT}/scripts/lib/converge.sh"

INVESTIGATOR_NS="${INVESTIGATOR_NAMESPACE:-acs-investigator}"
EXT_NS="${EXT_NAMESPACE:-test-range-ext}"
GITOPS_NS="${GITOPS_NAMESPACE:-openshift-gitops}"
ACCEPTED_SOURCES="acs-week acs-week-reference"

failures=0
fail() { log_err "$1"; [ -n "${2:-}" ] && log_hint "$2"; failures=$(( failures + 1 )); }

printf '%sPath D preflight%s\n' "${C_BOLD}" "${C_OFF}"

# ---- 1. the dependency that defines Path D --------------------------------

log_stage "predictive model"
raw="$(oc get configmap predictive-model -n "${INVESTIGATOR_NS}" \
  -o jsonpath='{.data.model\.json}' 2>/dev/null || true)"

if [ -z "${raw}" ] || [ "${raw}" = "{}" ]; then
  fail "no predictive model on this cluster" \
    "scripts/demo/import-predictive-model.sh    # or complete Path C"
else
  source_name="$(printf '%s' "${raw}" | python3 -c \
    'import json,sys
try:
    a = json.loads(sys.stdin.read() or "{}")
except Exception:
    print(""); raise SystemExit
print(a.get("source","") if ("svm" in a and "predictive" in a) else "")' 2>/dev/null)"
  case " ${ACCEPTED_SOURCES} " in
    *" ${source_name} "*)
      log_ok "model present, source: ${source_name}"
      [ "${source_name}" = "acs-week-reference" ] && \
        log_info "reference artifact, not a capture from this cluster — say so when presenting"
      ;;
    "")
      fail "predictive-model exists but is not a usable artifact" \
        "oc get cm predictive-model -n ${INVESTIGATOR_NS} -o yaml" ;;
    *)
      fail "model source is '${source_name}', expected one of: ${ACCEPTED_SOURCES}" \
        "scripts/demo/import-predictive-model.sh" ;;
  esac
fi

# A model the scorer cannot read is the same as no model: predictive-mcp
# silently falls back to a fixture-trained artifact.
log_stage "scorer"
if deployment_available "${INVESTIGATOR_NS}" predictive-mcp; then
  log_ok "predictive-mcp available"
else
  fail "predictive-mcp is not available" "oc get pods -n ${INVESTIGATOR_NS}"
fi
if deployment_available "${INVESTIGATOR_NS}" acs-investigator; then
  log_ok "acs-investigator available"
else
  fail "acs-investigator is not available" "oc get pods -n ${INVESTIGATOR_NS}"
fi

# ---- 2. the scenario's own workloads --------------------------------------

log_stage "external namespace"
if oc get namespace "${EXT_NS}" >/dev/null 2>&1; then
  log_ok "namespace ${EXT_NS}"
else
  fail "namespace ${EXT_NS} does not exist" \
    "oc apply -k gitops/argocd/overlays/demo-external"
fi

if oc get application acs-ai-overwatch-external -n "${GITOPS_NS}" >/dev/null 2>&1; then
  if app_synced acs-ai-overwatch-external; then
    log_ok "Application acs-ai-overwatch-external Synced"
  else
    fail "Application acs-ai-overwatch-external is not Synced" \
      "oc get application acs-ai-overwatch-external -n ${GITOPS_NS}"
  fi
else
  fail "Application acs-ai-overwatch-external not found" \
    "oc apply -k gitops/argocd/overlays/demo-external"
fi

if deployment_available "${EXT_NS}" pushy-pat; then
  log_ok "pushy-pat running in ${EXT_NS}"
else
  fail "pushy-pat is not available in ${EXT_NS}" \
    "oc get pods -n ${EXT_NS}; oc get imagestream pushy-pat -n acs-agent-builder"
fi

# ---- 3. the controls that have to be watching -----------------------------

log_stage "controls"
for policy in test-range-ext-pushy-pat-privilege-escalation \
              test-range-ext-pushy-pat-privileged-workload; do
  if oc get securitypolicy "${policy}" -n stackrox >/dev/null 2>&1; then
    log_ok "policy ${policy}"
  else
    fail "SecurityPolicy ${policy} is missing" \
      "oc get securitypolicy -n stackrox | grep test-range-ext"
  fi
done

if deployment_available stackrox central; then
  log_ok "ACS Central available"
else
  fail "ACS Central is not available" "oc get pods -n stackrox"
fi

if deployment_available "${WARDEN_NAMESPACE:-acs-warden}" acs-warden; then
  log_ok "Warden available"
else
  fail "acs-warden is not available" "oc get pods -n ${WARDEN_NAMESPACE:-acs-warden}"
fi

webhook="$(oc get cm mattermost-acs-integration -n monitoring \
  -o jsonpath='{.data.ACS_INCOMING_WEBHOOK_URL}' 2>/dev/null || true)"
if [ -n "${webhook}" ]; then
  log_ok "Mattermost webhook configured"
else
  log_warn "Mattermost webhook not configured; the approval step will have no audience"
fi

# ---- verdict ---------------------------------------------------------------

echo
if [ "${failures}" -gt 0 ]; then
  printf '%sPath D is not ready: %s check(s) failed.%s\n' "${C_RED}" "${failures}" "${C_OFF}" >&2
  echo "Path D is deliberately not runnable without a predictive model and its" >&2
  echo "own namespace. Fix the items above and run this again." >&2
  exit 1
fi
printf '%sPath D is ready.%s\n\n' "${C_GREEN}" "${C_OFF}"
cat <<EOF
Run the scenario:

  # 1. the live external attack, appended to the captured window
  scripts/demo/privilege-traffic.sh --compress 10m --append-quorum

  # 2. the correlation and the vote
  scripts/demo/quorum.sh campaign

Then watch Mattermost Town Square for the cooldown and the approval gate.
EOF
