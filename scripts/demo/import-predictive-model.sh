#!/usr/bin/env bash
# Load a predictive model artifact onto the cluster.
#
#   scripts/demo/import-predictive-model.sh
#   scripts/demo/import-predictive-model.sh path/to/model.json
#
# Path D depends on a predictive model and will not run without one. There are
# two honest ways to have one:
#
#   captured   Path C ran its week on this cluster and day-5 training
#              published source: acs-week. Nothing to import.
#   imported   This script loads the committed reference artifact, which was
#              generated from the same collector functions a real capture
#              uses. It is labelled source: acs-week-reference so nobody can
#              mistake it for evidence this cluster gathered.
#
# Importing over a real capture is refused unless you pass --force, because
# the capture is the thing that took a week.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEFAULT_ARTIFACT="${ROOT}/agents/predictive/models/reference-week.json"
INVESTIGATOR_NS="${INVESTIGATOR_NAMESPACE:-acs-investigator}"
FORCE=false
ARTIFACT=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --force) FORCE=true; shift ;;
    -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "Unknown option: $1" >&2; exit 2 ;;
    *) ARTIFACT="$1"; shift ;;
  esac
done
ARTIFACT="${ARTIFACT:-${DEFAULT_ARTIFACT}}"

if [[ ! -f "${ARTIFACT}" ]]; then
  echo "No such artifact: ${ARTIFACT}" >&2
  echo "Generate the reference model with: python3 scripts/generate-predictive-artifacts.py" >&2
  exit 1
fi

# A malformed artifact silently falls back to the fixture-trained model inside
# predictive-mcp, which is exactly the failure this script exists to avoid.
python3 - "${ARTIFACT}" <<'PY'
import json, sys
path = sys.argv[1]
try:
    a = json.load(open(path))
except json.JSONDecodeError as exc:
    sys.exit(f"{path} is not valid JSON: {exc}")
missing = [k for k in ("svm", "predictive", "threshold") if k not in a]
if missing:
    sys.exit(f"{path} is not a model artifact; missing {missing}")
print(f"  artifact source : {a.get('source', '<unset>')}")
print(f"  threshold       : {a.get('threshold')}")
print(f"  passages        : {len(a.get('passages') or [])}")
PY

current="$(oc get cm predictive-model -n "${INVESTIGATOR_NS}" \
  -o jsonpath='{.data.model\.json}' 2>/dev/null || true)"
current_source="$(printf '%s' "${current}" | python3 -c \
  'import json,sys; print((json.loads(sys.stdin.read() or "{}") or {}).get("source",""))' 2>/dev/null || true)"

if [[ "${current_source}" == "acs-week" && "${FORCE}" != true ]]; then
  echo
  echo "This cluster already has a captured model (source: acs-week)." >&2
  echo "That took a week to earn. Importing would overwrite it." >&2
  echo "Re-run with --force if you really mean to replace it." >&2
  exit 1
fi
[[ -n "${current_source}" ]] && echo "  replacing       : ${current_source}"

oc create configmap predictive-model \
  -n "${INVESTIGATOR_NS}" \
  --from-file=model.json="${ARTIFACT}" \
  --dry-run=client -o yaml | oc apply -f - >/dev/null

# predictive-mcp reads the artifact from a mounted ConfigMap. A kubelet can
# take about a minute to project the change, and the demo posts its alert
# immediately after, so restart rather than hope.
oc -n "${INVESTIGATOR_NS}" rollout restart deploy/predictive-mcp >/dev/null 2>&1 || true
oc -n "${INVESTIGATOR_NS}" rollout status deploy/predictive-mcp --timeout=180s >/dev/null 2>&1 || true

echo
echo "Imported into ConfigMap predictive-model (${INVESTIGATOR_NS}) and restarted predictive-mcp."
echo "Path D's preflight will now pass: scripts/demo/path-d-preflight.sh"
