#!/usr/bin/env bash
# Create the foothold token on this cluster and print the Secret for the outside cluster.
# The token is not written into the repo.
#   scripts/demo/bootstrap-traffic-token.sh --demo /path/to/demo.kubeconfig
set -euo pipefail

DEMO_KUBECONFIG="${KUBECONFIG:-}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --demo)
      DEMO_KUBECONFIG="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${DEMO_KUBECONFIG}" ]]; then
  echo "Pass --demo with the demo cluster kubeconfig." >&2
  exit 2
fi

OC=(oc --kubeconfig "${DEMO_KUBECONFIG}")
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APPS="$("${OC[@]}" get ingress.config.openshift.io cluster -o jsonpath='{.spec.domain}')"

helm template overwatch "${ROOT}/gitops/helm/acs-ai-overwatch" \
  -f "${ROOT}/gitops/helm/acs-ai-overwatch/values.yaml" \
  -f "${ROOT}/gitops/helm/acs-ai-overwatch/values-poc.yaml" \
  --set cluster.appsDomain="${APPS}" \
  --set clusterDiscovery.enabled=false \
  --show-only templates/exterior-probe.yaml \
  --show-only templates/ai-blurb.yaml \
  | "${OC[@]}" apply -f - >&2

"${OC[@]}" apply -f - >&2 <<'EOF'
apiVersion: v1
kind: Secret
metadata:
  name: exterior-probe-token
  namespace: workload-traffic
  annotations:
    kubernetes.io/service-account.name: exterior-probe
type: kubernetes.io/service-account-token
EOF

TOKEN=""
for _ in $(seq 1 30); do
  TOKEN="$("${OC[@]}" get secret exterior-probe-token -n workload-traffic -o jsonpath='{.data.token}' 2>/dev/null || true)"
  if [[ -n "${TOKEN}" ]]; then
    TOKEN="$(printf '%s' "${TOKEN}" | base64 -d)"
    break
  fi
  sleep 2
done
if [[ -z "${TOKEN}" ]]; then
  echo "The foothold token was not issued." >&2
  exit 1
fi
echo "Foothold token is ready. Printing the outside-cluster Secret." >&2

API="$("${OC[@]}" whoami --show-server)"
HOST="$("${OC[@]}" get route ai-blurb -n test-range -o jsonpath='{.spec.host}')"
IMAGE="image-registry.openshift-image-registry.svc:5000/acs-agent-builder/pushy-pat:latest"

cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: demo-cluster-api
  namespace: exterior-probe
stringData:
  api-url: "${API}"
  token: "${TOKEN}"
  blurb-url: "https://${HOST}"
  namespace: workload-traffic
  image: "${IMAGE}"
EOF
