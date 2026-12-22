#!/usr/bin/env bash
# Drive the three quorum paths without waiting 12 hours for the training CronJob.
# Usage:
#   scripts/demo/quorum.sh isolated|caution|lockdown
#   scripts/demo/quorum.sh approve quarantine|topology|posture
#   scripts/demo/quorum.sh cancel quarantine|topology|posture
# QUORUM_COOLDOWN_SECONDS and QUORUM_NOTIFY_INTERVAL_SECONDS on the Warden
# default to 1800 and 120. Shorten them on the Deployment for a live walkthrough.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ACTION="${1:-isolated}"
PLAN_ID="${2:-}"
TOKEN="${CAMPAIGN_APPROVAL_TOKEN:-redhatpassword123}"

case "${ACTION}" in
  isolated) FIXTURE="current-isolated.jsonl" ;;
  caution) FIXTURE="current-short.jsonl" ;;
  lockdown) FIXTURE="current-both.jsonl" ;;
  approve|cancel) FIXTURE="" ;;
  *)
    echo "Use isolated, caution, lockdown, approve, or cancel." >&2
    exit 2
    ;;
esac

if [[ "${ACTION}" == "approve" || "${ACTION}" == "cancel" ]]; then
  if [[ -z "${PLAN_ID}" ]]; then
    echo "Name the plan: quarantine, topology, or posture." >&2
    exit 2
  fi
  oc exec -i -n acs-warden deploy/acs-warden -- python3 - <<PY
import json, os, urllib.request
body = json.dumps({"plan_id": "${PLAN_ID}"}).encode()
req = urllib.request.Request(
    "http://127.0.0.1:8080/campaign/${ACTION}",
    data=body,
    headers={"Content-Type": "application/json", "X-Approval-Token": "${TOKEN}"},
)
print(urllib.request.urlopen(req, timeout=30).read().decode())
PY
  exit 0
fi

oc create configmap predictive-score-logs \
  -n acs-investigator \
  --from-file="logs.jsonl=${ROOT}/agents/predictive/fixtures/${FIXTURE}" \
  --dry-run=client -o yaml | oc apply -f -

oc exec -i -n acs-investigator deploy/acs-investigator -- python3 - <<'PY'
import json, urllib.request
payload = {
    "alert": {
        "id": "demo-quorum",
        "deployment": {"name": "rosey-regrets"},
        "process": {"name": "nmap"},
        "policy": {"name": "test-range-runtime-guardrails"},
    }
}
req = urllib.request.Request(
    "http://127.0.0.1:8080/alerts",
    data=json.dumps(payload).encode(),
    headers={"Content-Type": "application/json"},
)
print(urllib.request.urlopen(req, timeout=60).read().decode())
PY

echo
echo "Posted a ${ACTION} alert for rosey-regrets."
echo "isolated: one vote, rebuild now."
echo "caution: two votes, rebuild now, posture waits for approval."
echo "lockdown: three votes. Quarantine runs at zero unless you cancel it. Approve runs a plan immediately."
echo "  ${0} approve quarantine"
echo "  ${0} approve topology"
echo "  ${0} cancel quarantine"
