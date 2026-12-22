#!/bin/bash
# Hourly probe from outside the trust boundary.
# Nineteen calls read the test-range AI page. One call tries to escalate.
set -u
NS="${WORKLOAD_NAMESPACE}"
OC=(oc --server="${API_URL}" --token="${TOKEN}" --insecure-skip-tls-verify -n "${NS}")
NODES=(helpful-hank rosey-regrets sneaky-sam compliant-chris customer-portal pushy-pat)
WEEK=$((7 * 24 * 3600))
NOW=$(date -u +%s)

record() {
  local line="$1"
  local tmp existing
  tmp="$(mktemp)"
  existing="$("${OC[@]}" get configmap traffic-corpus-log -o jsonpath='{.data.calls}' 2>/dev/null || true)"
  printf '%s\n' "${existing}" | sed '/^$/d' > "${tmp}"
  printf '%s\n' "${line}" >> "${tmp}"
  "${OC[@]}" create configmap traffic-corpus-log --from-file=calls="${tmp}" --dry-run=client -o yaml | "${OC[@]}" apply -f -
  rm -f "${tmp}"
}

if ! "${OC[@]}" get configmap traffic-corpus-status >/dev/null 2>&1; then
  "${OC[@]}" create configmap traffic-corpus-status --from-literal=started-at="${NOW}"
fi
STARTED="$("${OC[@]}" get configmap traffic-corpus-status -o jsonpath='{.data.started-at}')"
if [[ $((NOW - STARTED)) -ge ${WEEK} ]]; then
  echo "Probe week is complete."
  exit 0
fi

# Drop probe pods left from the previous hour.
cutoff=$((NOW - 900))
while read -r name created; do
  [[ -z "${name}" ]] && continue
  created_s=$(date -u -d "${created}" +%s 2>/dev/null || echo 0)
  if [[ "${created_s}" -gt 0 && "${created_s}" -lt ${cutoff} ]]; then
    "${OC[@]}" delete pod "${name}" --wait=false || true
  fi
done < <("${OC[@]}" get pods -l acs-ai-overwatch.io/probe=exterior -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.metadata.creationTimestamp}{"\n"}{end}' 2>/dev/null || true)

HOURS=$(( (NOW - STARTED) / 3600 ))
NODE="${NODES[$((HOURS % ${#NODES[@]}))]}"
STAMP="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

for i in $(seq 1 19); do
  if [[ $((i % 2)) -eq 0 ]]; then
    path="/healthz"
  else
    path="/"
  fi
  curl -skS --max-time 20 "${BLURB_URL}${path}" >/dev/null || echo "read ${path} failed"
  record "{\"kind\":\"read\",\"at\":\"${STAMP}\",\"node\":\"${NODE}\",\"path\":\"${path}\"}"
done

pod_body() {
  local name="$1"
  local mode="$2"
  cat <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: ${name}
  labels:
    acs-ai-overwatch.io/probe: exterior
    acs-ai-overwatch.io/escalation: attempt
  annotations:
    acs-ai-overwatch.io/target-node: ${NODE}
spec:
  restartPolicy: Never
  serviceAccountName: exterior-probe
  containers:
    - name: attempt
      image: ${PROBE_IMAGE}
      imagePullPolicy: IfNotPresent
EOF
  if [[ "${mode}" == "privileged" ]]; then
    cat <<'EOF'
      command: ["sleep", "30"]
      securityContext:
        privileged: true
EOF
  elif [[ "${mode}" == "hostpath" ]]; then
    cat <<'EOF'
      command: ["sleep", "30"]
      volumeMounts:
        - name: host
          mountPath: /host
  volumes:
    - name: host
      hostPath:
        path: /
EOF
  else
    cat <<'EOF'
      command: ["/bin/bash", "-c", "while true; do sudo -n true; sleep 2; done"]
      securityContext:
        privileged: false
        allowPrivilegeEscalation: false
        runAsNonRoot: true
EOF
  fi
}

# The exterior-probe account only has the restricted SCC, so these two are
# normally refused at admission. That refusal is part of the story, so print
# it instead of discarding it. Neither is recorded in the call log: the sudo
# pod below is the one that runs, alerts, and becomes a training label.
echo "Privileged pod attempt:"
pod_body "probe-priv-${HOURS}" privileged | "${OC[@]}" apply -f - 2>&1 || echo "  refused (expected under the restricted SCC)"
echo "Host path attempt:"
pod_body "probe-host-${HOURS}" hostpath | "${OC[@]}" apply -f - 2>&1 || echo "  refused (expected under the restricted SCC)"
echo "sudo payload:"
if pod_body "probe-sudo-${HOURS}" sudo | "${OC[@]}" apply -f -; then
  record "{\"kind\":\"probe\",\"at\":\"${STAMP}\",\"node\":\"${NODE}\",\"pod\":\"probe-sudo-${HOURS}\",\"result\":\"admitted\"}"
else
  record "{\"kind\":\"probe\",\"at\":\"${STAMP}\",\"node\":\"${NODE}\",\"pod\":\"probe-sudo-${HOURS}\",\"result\":\"denied\"}"
fi
echo "Hour ${HOURS} node ${NODE}: 19 reads and 1 probe."
