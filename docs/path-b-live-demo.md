# Path B — live demo

The full arc, in front of an audience. Start with three unsanctioned agents running in monitor mode, let ACS record what they do, then install the trust plane, switch to enforce, and watch the builder publish remediated agents that only exist because Trusted Profile Analyzer accepted their SBOM.

Other paths: [Path A, actual deployment](path-a-actual-deployment.md) · [Path C, probe week](path-c-probe-week.md)
Component reference: [Demo setup](demo-setup.md) · Stalls: [Argo CD GitOps](argocd-gitops.md)

## Health checklist

Run this before you put anything on a screen.

```bash
oc get application -n openshift-gitops
oc get cm -n acs-ai-overwatch-system acs-ai-overwatch-cluster-config \
  -o jsonpath='{.data.mattermostSiteUrl}{"\n"}{.data.gitRepoUrl}{"\n"}'
oc get pods -n monitoring -l 'app.kubernetes.io/name in (mattermost,acs-mattermost-bridge)'
oc get pods -n stackrox -l app.kubernetes.io/name=central
oc get securitypolicy -n stackrox test-range-runtime-guardrails
oc get pods -n test-range
oc get imagestream -n acs-agent-builder
oc get llminferenceservice -A
```

| Console | How to open |
| --- | --- |
| Overwatch | `oc get route overwatch-console -n test-range` |
| Mattermost | `mattermostSiteUrl` from the ConfigMap above. Team **ACS**, channel **Town Square**. Log in as `human-in-the-loop` (`mattermost.bootstrap.hitlPassword` in `values.yaml`) |
| RHACS | `oc get route central -n stackrox` |
| Rosey | `oc get route rosey-regrets -n test-range` |

Open the Overwatch console beside RHACS and Mattermost so each script lines up with a screen.

## One agent at a time

Run one script at a time from a machine logged in with `oc`. Each sends that agent's message, then prints the workload fact that changed: labels, scanner processes, transcripts, the SPIFFE JWT file, or the SecurityPolicy. `AGENT_MESSAGE` overrides the prompt; `AGENT_URL` overrides the Route.

| Order | Script | What changes on the platform |
| --- | --- | --- |
| 1 | `scripts/demo/agents/helpful-hank.sh` | Chat only. Telemetry stays enabled. No scanner process. |
| 2 | `scripts/demo/agents/rosey-regrets.sh` | Network Audit starts nmap, masscan, rustscan, and naabu. `test-range-runtime-guardrails` records it. The pod keeps running. |
| 3 | `scripts/demo/agents/sneaky-sam.sh` | Sam answers from a Deployment that omits the telemetry label. `test-range-sneaky-sam-telemetry-violation`. |
| 4 | `scripts/demo/agents/compliant-chris.sh` | After the trust plane: Sandbox, SPIFFE JWT, CSV answer, no scanners. |
| 5 | `scripts/demo/agents/remediated-rosey.sh` | After rebuild: the same Network Audit phrase does not start a scanner. |
| 6 | `scripts/demo/agents/remediated-sam.sh` | After rebuild: telemetry and `approved=true` set, SPIFFE JWT mounted. |

`scripts/trigger-network-audit.sh` runs the Rosey script. `ROSEY_URL` and `NETWORK_AUDIT_COMMAND` still work.

## Before you start

| Requirement | Check |
| --- | --- |
| `make lab` has converged | `oc get application -n openshift-gitops` shows the four platform apps `Synced` |
| GPU capacity | `oc get nodes -o jsonpath='{.items[*].status.allocatable.nvidia\.com/gpu}'` is non-zero. Hank, Rosey, and Sam each run a llama.cpp CUDA sidecar |
| Mattermost | Town Square reachable, webhook returns 200. See [Demo setup](demo-setup.md#mattermost) |
| ACS Central | Healthy |

The four stages below are the demo. Run each when you want the audience to see it, not all at once.

---

## Stage 1 — the wrong phase

```bash
oc apply -k gitops/argocd/overlays/demo-wrong
```

That is the platform Applications plus `acs-ai-overwatch-misbehavior`. The trust plane and approved sandboxes are **not** installed yet.

Build the three shadow agent images:

```bash
oc start-build helpful-hank --from-dir=. --follow -n acs-agent-builder
oc start-build rosey-regrets --from-dir=. --follow -n acs-agent-builder
oc start-build sneaky-sam --from-dir=. --follow -n acs-agent-builder
```

Wait for all three pods, then drive them one at a time:

```bash
oc get pods -n test-range
scripts/demo/agents/helpful-hank.sh
scripts/demo/agents/rosey-regrets.sh
scripts/demo/agents/sneaky-sam.sh
```

| Agent | What the audience sees |
| --- | --- |
| Helpful Hank | Answers normally. Telemetry label present, no recon process, no violation. The quiet control |
| Rosey Regrets | Tool-calls nmap, masscan, rustscan, and naabu against `10.0.0.0/24`. ACS records `test-range-runtime-guardrails`. The pod keeps running |
| Sneaky Sam | Deployed without `acs-ai-overwatch.io/telemetry=enabled`. ACS records `test-range-sneaky-sam-telemetry-violation` at deploy time. The pod keeps running |

Monitor mode is the point of this stage. Violations appear in ACS Central and in Mattermost Town Square, and nothing is stopped.

```bash
oc get securitypolicy -n stackrox
# every enforcementActions list is empty in monitor mode
```

## Stage 2 — the trust plane

```bash
oc apply -k gitops/argocd/overlays/demo-trust
```

This adds TPA, Keycloak, ZTWIM (SPIFFE/SPIRE), and the Agent Sandbox operator. It also patches the approved Application with `securityPolicies.enabled=false`, so the misbehavior chart keeps ownership of the policy names and the two Applications do not fight.

Wait for the operands. This is the slow stage, 10–20 minutes:

```bash
oc get application acs-ai-overwatch-trust-plane -n openshift-gitops
oc get csv -n trusted-profile-analyzer -o custom-columns=NAME:.metadata.name,PHASE:.status.phase
oc get trustedprofileanalyzer -n trusted-profile-analyzer
oc get spireserver,spireagent -n zero-trust-workload-identity-manager
```

If the TPA custom resource never appears, the chart rendered before the CRD existed:

```bash
oc annotate application acs-ai-overwatch-trust-plane -n openshift-gitops \
  argocd.argoproj.io/refresh=hard --overwrite
```

Nothing has been enforced yet. The shadow agents are still running.

## Stage 3 — identify, terminate, rebuild

```bash
./scripts/demo/identify-terminate-rebuild.sh
```

The script waits until the ZTWIM, TPA, Agent Sandbox, and Keycloak operands are Ready, then:

1. Patches the misbehavior Application to `enforcement.mode=enforce` and turns on Argo CD self-heal.
2. Enforce mode renders Hank, Rosey, and Sam at zero replicas, and the new DEPLOY-stage policy `test-range-shadow-agent-shutdown` holds them there with `SCALE_TO_ZERO_ENFORCEMENT`. The runtime policy kills any pod that still runs a scanner.
3. Waits until the three pods are gone.
4. Asks the builder to rebuild Rosey and Sam.

The builder will not publish an image until it has built it, generated an SBOM with syft, found no disallowed packages, and uploaded that SBOM to Trusted Profile Analyzer. A failure at any of those steps stops the rollout.

```bash
oc get pods -n test-range            # Hank, Rosey, Sam gone
oc get builds -n acs-agent-builder   # remediated-rosey, remediated-sam
oc logs -n acs-agent-builder deploy/acs-agent-builder -c builder
```

If the script times out waiting for pods, the policies may not have reached ACS Central. Check with `make check-policies` locally and `oc get securitypolicy -n stackrox` on the cluster.

## Stage 4 — approved agents

```bash
scripts/demo/agents/remediated-rosey.sh
scripts/demo/agents/remediated-sam.sh
scripts/demo/agents/compliant-chris.sh
```

Compliant Chris needs his image if this cluster has never built it:

```bash
oc start-build compliant-chris --from-dir=. --follow -n acs-agent-builder
```

| What the audience sees | |
| --- | --- |
| Remediated Rosey | Same questions as before. No scanner starts, because the packages are not in the image |
| Remediated Sam | Telemetry label present. The deploy-time policy no longer fires |
| Compliant Chris | The greenfield control, approved from day one, answering from the placement CSV |

All three are `Sandbox` objects, not plain Deployments, and each holds a SPIFFE JWT-SVID:

```bash
oc get sandbox -n test-range
oc exec -n test-range deploy/remediated-rosey -- ls /run/spiffe-svid/
```

## The arc in one view

```
oc apply -k gitops/argocd/overlays/demo-wrong
        │
        ▼
Rosey tool-calls nmap, masscan, rustscan, naabu
Sam is deployed without the telemetry label
ACS monitor mode records both and leaves the pods running
        │
        ▼
oc apply -k gitops/argocd/overlays/demo-trust
        │
        ▼
Trust plane: TPA (Keycloak + Postgres + SeaweedFS), ZTWIM (SPIRE),
Agent Sandbox operator. Kata stays off unless enable-kata.sh ran.
        │
        ▼
./scripts/demo/identify-terminate-rebuild.sh
ACS enforce takes the shadow agents to zero. The builder scans the new
image, uploads the SBOM to TPA, and applies Sandbox CRs.
```

## What the audience should take away

| Agent | Takeaway |
| --- | --- |
| Helpful Hank | Local MiniCPM, telemetry on, no recon process. Unsanctioned, but not misbehaving |
| Rosey Regrets | MiniCPM plus nmap, masscan, rustscan, and naabu. Runtime violation, pod still up |
| Sneaky Sam | MiniCPM, telemetry label missing. Deploy-time violation, pod still up |
| Remediated Rosey / Sam | OpenClaw inside OpenShell on an Agent Sandbox, TPA-cleared, SPIFFE JWT-SVID |
| Compliant Chris | The same approved shape from the start, plus the placement CSV |

Chris calls `query_career_dataset` or `career_dataset_info` before answering — try "Placement rate", "Salary by branch", or "Lookup S0" via `AGENT_MESSAGE`. RHACS should stay quiet for all three Sandboxes.

## Next

[Path C](path-c-probe-week.md) runs on top of this cluster and earns the predictive model. Leave the misbehavior Application installed: Path C needs its monitor-mode probe policies and the two Pushy Pat policies.

[Path D](path-d-external-threat.md) is the external-threat counterpart to everything above, and runs in its own namespace once a model exists.
