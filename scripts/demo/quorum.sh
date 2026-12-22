#!/usr/bin/env bash
# Drive the three quorum paths without waiting 12 hours for the training CronJob.
# Usage:
#   scripts/demo/quorum.sh isolated|caution|lockdown|campaign
#   scripts/demo/quorum.sh approve quarantine|topology|posture
#   scripts/demo/quorum.sh cancel quarantine|topology|posture
# Alert posts wait until day-5 training publishes source acs-week.
# campaign posts the Pushy Pat payload and leaves the week's score logs in place.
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
  campaign) FIXTURE="" ;;
  approve|cancel) FIXTURE="" ;;
  *)
    echo "Use isolated, caution, lockdown, campaign, approve, or cancel." >&2
    exit 2
    ;;
esac

# The investigator reads predictive-score-logs and the MCP reads
# predictive-model from mounted ConfigMaps. A kubelet can take about a minute
# to project a changed ConfigMap, and this script posts the alert straight
# after writing one, so without this the demo scores the previous fixture.
refresh_mounts() {
  oc -n acs-investigator rollout restart deploy/acs-investigator deploy/predictive-mcp >/dev/null
  oc -n acs-investigator rollout status deploy/acs-investigator --timeout=180s >/dev/null
  oc -n acs-investigator rollout status deploy/predictive-mcp --timeout=180s >/dev/null
}

require_acs_week() {
  local raw
  raw="$(oc get configmap predictive-model -n acs-investigator -o jsonpath='{.data.model\.json}' 2>/dev/null || true)"
  if ! printf '%s' "${raw}" | python3 -c 'import json,sys; raise SystemExit(0 if json.loads(sys.stdin.read() or "{}").get("source")=="acs-week" else 1)'; then
    echo "Day-5 training has not published the model yet. The quorum demo waits for source acs-week." >&2
    exit 1
  fi
}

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

require_acs_week

if [[ "${ACTION}" == "campaign" ]]; then
  # Picks up the model day-5 training published, without touching the score logs.
  refresh_mounts
  oc exec -i -n acs-investigator deploy/acs-investigator -- python3 - <<'PY'
import json, urllib.request
payload = {
    "alert": {
        "id": "pushy-hard-payload",
        "deployment": {"name": "pushy-pat"},
        "process": {"name": "sudo"},
        "policy": {"name": "test-range-pushy-pat-privilege-escalation"},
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
  echo "Posted the Pushy Pat hard payload. ACS stops that pod."
  echo "With the week's probes in the score window this is the 3 of 3 path."
  exit 0
fi

oc create configmap predictive-score-logs \
  -n acs-investigator \
  --from-file="logs.jsonl=${ROOT}/agents/predictive/fixtures/${FIXTURE}" \
  --dry-run=client -o yaml | oc apply -f -

refresh_mounts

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
