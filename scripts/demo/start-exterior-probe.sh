#!/usr/bin/env bash
# Start the week-long probe on a standard OpenShift cluster and the AI page on this one.
#   scripts/demo/start-exterior-probe.sh --demo demo.kubeconfig --outside outside.kubeconfig
set -euo pipefail

DEMO_KUBECONFIG=""
OUTSIDE_KUBECONFIG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --demo)
      DEMO_KUBECONFIG="$2"
      shift 2
      ;;
    --outside)
      OUTSIDE_KUBECONFIG="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${DEMO_KUBECONFIG}" || -z "${OUTSIDE_KUBECONFIG}" ]]; then
  echo "Pass --demo and --outside kubeconfig files." >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SECRET="$(mktemp)"
chmod 600 "${SECRET}"
trap 'rm -f "${SECRET}"' EXIT

KUBECONFIG="${DEMO_KUBECONFIG}" "${ROOT}/scripts/demo/bootstrap-traffic-token.sh" --demo "${DEMO_KUBECONFIG}" > "${SECRET}"

oc --kubeconfig "${OUTSIDE_KUBECONFIG}" apply -k "${ROOT}/gitops/traffic-generator"
oc --kubeconfig "${OUTSIDE_KUBECONFIG}" apply -f "${SECRET}"
oc --kubeconfig "${OUTSIDE_KUBECONFIG}" create job "exterior-probe-now-$(date +%s)" --from=cronjob/exterior-probe -n exterior-probe

HOST="$(oc --kubeconfig "${DEMO_KUBECONFIG}" get route ai-blurb -n test-range -o jsonpath='{.spec.host}')"
echo "Probe CronJob is running on the outside cluster."
echo "AI page: https://${HOST}"
