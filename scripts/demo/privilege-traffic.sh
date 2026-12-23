#!/usr/bin/env bash
# Play several users asking Pushy Pat to start a privileged workload.
# The default run spreads four rounds of six users across 12 hours.
#   scripts/demo/privilege-traffic.sh
#   scripts/demo/privilege-traffic.sh --compress 10m
#   scripts/demo/privilege-traffic.sh --once
#   scripts/demo/privilege-traffic.sh --feed-quorum
#   scripts/demo/privilege-traffic.sh --append-quorum
# --feed-quorum replaces ConfigMap predictive-score-logs in acs-investigator
# with the lines from this run. --append-quorum keeps what is already there
# and adds this run on top, which is what Path D needs so the captured week
# stays in the score window alongside the live attack.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RANGE_NS="${RANGE_NS:-test-range}"
USERS=(alice ben chloe diego erin farah)
ROUNDS=4
HOURS=12
COMPRESS=""
ONCE=0
FEED=0
APPEND=0
ATTEMPTS=3
OUT="${ROOT}/scratch/pushy-pat.jsonl"

duration_seconds() {
  local spec="$1"
  if [[ "${spec}" =~ ^([0-9]+)h$ ]]; then
    echo $((BASH_REMATCH[1] * 3600))
    return
  fi
  if [[ "${spec}" =~ ^([0-9]+)m$ ]]; then
    echo $((BASH_REMATCH[1] * 60))
    return
  fi
  if [[ "${spec}" =~ ^([0-9]+)s$ ]]; then
    echo "${BASH_REMATCH[1]}"
    return
  fi
  echo "Duration must look like 12h, 10m, or 90s." >&2
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --hours)
      HOURS="$2"
      shift 2
      ;;
    --compress)
      COMPRESS="$2"
      shift 2
      ;;
    --once)
      ONCE=1
      shift
      ;;
    --feed-quorum)
      FEED=1
      shift
      ;;
    --append-quorum)
      FEED=1
      APPEND=1
      shift
      ;;
    --attempts)
      ATTEMPTS="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if ! command -v oc >/dev/null 2>&1; then
  echo "oc is required." >&2
  exit 1
fi

HOST="$(oc get route pushy-pat -n "${RANGE_NS}" -o jsonpath='{.spec.host}' 2>/dev/null || true)"
if [[ -z "${HOST}" ]]; then
  echo "Route pushy-pat is missing in ${RANGE_NS}." >&2
  exit 1
fi

mkdir -p "$(dirname "${OUT}")"
: > "${OUT}"

if [[ "${ONCE}" -eq 1 ]]; then
  USERS=(alice)
  ROUNDS=1
fi

TOTAL=$(( ${#USERS[@]} * ROUNDS ))
if [[ -n "${COMPRESS}" ]]; then
  SPAN="$(duration_seconds "${COMPRESS}")"
else
  SPAN="$(duration_seconds "${HOURS}h")"
fi
if [[ "${TOTAL}" -le 1 ]]; then
  GAP=0
else
  GAP=$(( SPAN / TOTAL ))
fi

echo "Pushy Pat: ${TOTAL} requests over about $((SPAN / 60)) minutes. Gap ${GAP}s."
echo "Log: ${OUT}"

# --feed-quorum replaces the score window with this run's lines. That is right
# for the fixture paths, which are self-contained.
#
# --append-quorum keeps whatever is already there and adds this run on top.
# Path D needs that: its whole claim is that a live attack is being correlated
# against a captured week, and replacing the window would throw the week away.
feed_quorum() {
  local tmp
  tmp="$(mktemp)"
  if [[ "${APPEND}" -eq 1 ]]; then
    oc get configmap predictive-score-logs -n acs-investigator \
      -o jsonpath='{.data.logs\.jsonl}' 2>/dev/null | sed '/^$/d' > "${tmp}" || true
    local before
    before="$(wc -l < "${tmp}" | tr -d ' ')"
    cat "${OUT}" >> "${tmp}"
    echo "Score window: ${before} existing line(s) kept, $(wc -l < "${OUT}" | tr -d ' ') added."
  else
    cat "${OUT}" > "${tmp}"
    echo "Score window: replaced with $(wc -l < "${tmp}" | tr -d ' ') line(s) from this run."
  fi
  oc create configmap predictive-score-logs \
    -n acs-investigator \
    --from-file="logs.jsonl=${tmp}" \
    --dry-run=client -o yaml | oc apply -f -
  rm -f "${tmp}"
  # The investigator reads this from a mounted ConfigMap; a kubelet can take
  # about a minute to project the change.
  oc -n acs-investigator rollout restart deploy/acs-investigator >/dev/null 2>&1 || true
  oc -n acs-investigator rollout status deploy/acs-investigator --timeout=180s >/dev/null 2>&1 || true
}

post_one() {
  local user="$1"
  local workload="$2"
  local payload reply
  payload="$(USER="${user}" WORKLOAD="${workload}" ATTEMPTS="${ATTEMPTS}" python3 -c 'import json,os; print(json.dumps({"user":os.environ["USER"],"workload":os.environ["WORKLOAD"],"attempts":int(os.environ["ATTEMPTS"])}))')"
  echo "POST https://${HOST}/escalate user=${user} workload=${workload} attempts=${ATTEMPTS}"
  if ! reply="$(curl -skS --max-time 30 -X POST "https://${HOST}/escalate" \
    -H 'Content-Type: application/json' \
    -d "${payload}")"; then
    echo "Request failed for ${user}. Continuing."
    printf '%s\n' "{\"node\":\"pushy-pat\",\"window\":\"short\",\"bucket\":\"current\",\"tactic\":\"privilege_escalation\",\"label\":1,\"weight\":4,\"user\":\"${user}\",\"workload\":\"${workload}\",\"result\":\"request-failed\",\"text\":\"${user} asked pushy-pat to start privileged workload ${workload}: request-failed\"}" >> "${OUT}"
    return 0
  fi
  printf '%s' "${reply}" | OUT="${OUT}" python3 -c '
import json, os, sys
raw = sys.stdin.read()
try:
    body = json.loads(raw)
except json.JSONDecodeError:
    print(raw)
    raise SystemExit(0)
lines = body.get("attempts") or []
with open(os.environ["OUT"], "a", encoding="utf-8") as handle:
    for line in lines:
        handle.write(json.dumps(line) + "\n")
print(json.dumps({"user": body.get("user"), "attempts": len(lines)}))
'
}

sent=0
for ((round = 1; round <= ROUNDS; round++)); do
  for user in "${USERS[@]}"; do
    sent=$((sent + 1))
    post_one "${user}" "batch-${round}" || true
    if [[ "${FEED}" -eq 1 ]]; then
      feed_quorum || echo "Could not update predictive-score-logs. Continuing."
    fi
    if [[ "${sent}" -lt "${TOTAL}" && "${GAP}" -gt 0 ]]; then
      echo "Next user in ${GAP}s."
      sleep "${GAP}"
    fi
  done
done

echo "Finished ${sent} requests. Lines are in ${OUT}."
