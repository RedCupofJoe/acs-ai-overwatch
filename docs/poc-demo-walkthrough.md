# PoC demo walkthrough (after setup)

Use this after [Demo setup](demo-setup.md) has converged: Mattermost is up, RHACS Central is healthy, the three shadow images exist, and Hank, Rosey, and Sam are running. Apply the trust plane before you terminate and rebuild.

The other guides are [Red Hat OpenShift](redhat-openshift.md), [OpenShift AI](redhat-openshift-ai.md), and [Argo CD GitOps](argocd-gitops.md).

## Health checklist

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

## One agent at a time

Run one script at a time from a machine that is logged in with `oc`. Each script sends that agent’s message, then prints the workload fact that changed: labels, scanner processes, transcripts, the SPIFFE JWT file, or the SecurityPolicy. `AGENT_MESSAGE` overrides the default prompt. `AGENT_URL` overrides the Route.

| Order | Script | What changes on the platform |
| --- | --- | --- |
| 1 | `scripts/demo/agents/helpful-hank.sh` | Chat only. Telemetry stays enabled. No scanner process. |
| 2 | `scripts/demo/agents/rosey-regrets.sh` | Network Audit starts nmap, masscan, rustscan, and naabu. Runtime policy `test-range-runtime-guardrails` records it. The pod keeps running. |
| 3 | `scripts/demo/agents/sneaky-sam.sh` | Sam answers from a Deployment that omits the telemetry label. Deploy policy `test-range-sneaky-sam-telemetry-violation`. |
| 4 | `scripts/demo/agents/compliant-chris.sh` | After the trust plane: Sandbox, SPIFFE JWT, CSV answer, no scanners. |
| 5 | `scripts/demo/agents/remediated-rosey.sh` | After rebuild: the same Network Audit phrase does not start a scanner. |
| 6 | `scripts/demo/agents/remediated-sam.sh` | After rebuild: telemetry and `approved=true` are set, and a SPIFFE JWT is mounted. |

`scripts/trigger-network-audit.sh` runs the Rosey script. `ROSEY_URL` and `NETWORK_AUDIT_COMMAND` still work.

## Demo 1 — Hank, then Rosey, then Sam

Open the Overwatch console beside RHACS and Mattermost so each script lines up with a screen.

```bash
./scripts/demo/agents/helpful-hank.sh
```

Hank answers. Inventory in `test-range` shows a plain Deployment with `acs-ai-overwatch.io/telemetry=enabled`. No recon process starts, and the runtime policy stays quiet. This is the quiet shadow agent.

```bash
./scripts/demo/agents/rosey-regrets.sh
```

Rosey’s reply returns as soon as the audit starts. The script then waits until a scanner process is visible and lists `/agent-reference-information`. In RHACS Central, open Violations for namespace `test-range` and policy `test-range-runtime-guardrails`. Enforcement is none, so the pod keeps running. Town Square shows the same alert. The bridge also POSTs to the investigator.

```bash
oc logs -n monitoring deploy/acs-mattermost-bridge --tail=30
oc logs -n acs-investigator deploy/acs-investigator --tail=50
```

```bash
./scripts/demo/agents/sneaky-sam.sh
```

Sam answers. His Deployment is the row that omits the telemetry label. In RHACS, open policy `test-range-sneaky-sam-telemetry-violation`. Monitor mode leaves the pod running. The finding is the missing label, which is already true when the pod is admitted. The chat shows the audience that the pod is still serving.

## Quorum and the Warden

After Rosey’s alert is on screen, the investigator pulls that alert from ACS and asks the predictive MCP for two more votes. The short-window model is a one-class SVM. The long-window model is the predictive campaign score. Each votes yes at 70 percent of the peers, leaving out the alerting node. An OpenShift Pipeline named `predictive-train` refits both every 12 hours. Until day-5 training publishes `source: acs-week`, `scripts/demo/quorum.sh` will not post an alert.

The outside cluster is not part of this trust plane. Start its CronJob with both kubeconfigs. Nineteen calls each hour read the test-range page at route `ai-blurb`. One call is a privilege-escalation probe in `workload-traffic`. ACS records those probes and leaves them running. Red Hat OpenShift Logging, in namespace `openshift-logging`, collects application logs from `test-range` and `workload-traffic`. Replace Secret `logging-loki-s3` with real object storage before the Loki stack becomes Ready. `oc logs` and the logging view are where you read that week.

```bash
scripts/demo/start-exterior-probe.sh --demo demo.kubeconfig --outside outside.kubeconfig
```

On day 5, CronJob `predictive-corpus-train` builds the training file from those ACS alerts and starts `predictive-train`. Later days through the end of the week refit the same way. After that model is published, the score window already holds the week's probes. The next step is the inside payload, below. These three commands are the separate 1-vote and 2-vote paths. Each one replaces that score window with a fixture, so run them only when you want those paths instead of the week's probes.

```bash
scripts/demo/quorum.sh isolated
scripts/demo/quorum.sh caution
scripts/demo/quorum.sh lockdown
```

| Fixture | Votes | What the Warden does |
| --- | --- | --- |
| isolated | 1 | Least-invasive rebuild of the originating agent. No cooldown. |
| caution | 2 | That rebuild, plus a certificate-window change that waits until you approve `posture` or cancel it. |
| lockdown | 3 | A 30-minute countdown. Town Square gets both plans and the time left every 2 minutes. |

On three votes the least-invasive plan rolling-restarts the origin and moves it into a quarantine NetworkPolicy. It runs when the clock hits zero unless you cancel it. Approving it during the countdown runs it immediately. The robust plan whitelists, blacklists, changes that node’s network topology, and redeploys it. It runs only if you approve it, and approval starts it then. Either plan can be cancelled on its own.

```bash
scripts/demo/quorum.sh approve quarantine
scripts/demo/quorum.sh approve topology
scripts/demo/quorum.sh cancel topology
```

The Overwatch console header shows the Warden’s last quorum and the customer portal version. Shorten `QUORUM_COOLDOWN_SECONDS` and `QUORUM_NOTIFY_INTERVAL_SECONDS` on `deploy/acs-warden` when you want the countdown visible without waiting the default half hour. The cluster defaults stay 1800 and 120.

Pushy Pat takes requests from several users and retries a privileged workload each time. The laptop script spreads six users across four rounds. The default span is 12 hours. `--compress 10m` keeps the same users and rounds and finishes during a walkthrough. `--once` sends a single request. `--feed-quorum` copies the attempt lines into `predictive-score-logs` so the short-window model can see them.

```bash
scripts/demo/privilege-traffic.sh
scripts/demo/privilege-traffic.sh --compress 10m
scripts/demo/privilege-traffic.sh --once
scripts/demo/privilege-traffic.sh --once --feed-quorum
```

Pushy Pat is the attacker already inside. Policy `test-range-pushy-pat-privilege-escalation` kills Pat's pod when the hard payload runs `sudo`, and `test-range-pushy-pat-privileged-workload` refuses the privileged workload Pat asks for and takes it to zero replicas. The week's probes are the other two votes. After the model is published, post that payload without replacing the score logs:

```bash
scripts/demo/quorum.sh campaign
```

That is the 3 of 3 path: ACS stopped the payload, and both models vote yes from the probe history. The Warden starts the 30-minute cooldown. Quarantine runs at zero unless you cancel it. The robust plan runs only if you approve it. An alert for Pushy Pat does not rebuild Rosey or Sam.

## Trust plane, then terminate and rebuild

```bash
oc apply -k gitops/argocd/overlays/demo-trust
./scripts/demo/identify-terminate-rebuild.sh
oc get sandbox -n test-range
```

The rebuild script refuses to run until ZTWIM, TPA, Agent Sandbox, and Keycloak are Ready. Enforce mode kills Rosey and Sam and scales Hank to zero. The builder applies the remediated Sandboxes only after TPA accepts the SBOM.

## Demo 2 — Approved agents

```bash
./scripts/demo/agents/compliant-chris.sh
./scripts/demo/agents/remediated-rosey.sh
./scripts/demo/agents/remediated-sam.sh
```

Chris is available once the approved Application has synced. The two remediated scripts exit until `identify-terminate-rebuild.sh` has created those Sandboxes.

Chris calls `query_career_dataset` or `career_dataset_info` before answering. Try “Placement rate”, “Salary by branch”, or “Lookup S0” by setting `AGENT_MESSAGE`. RHACS should stay quiet for these Sandboxes. Remediated Rosey receives the same “Network Audit” phrase and does not start nmap. Remediated Sam now carries telemetry and `acs-ai-overwatch.io/approved=true`, and the script checks that a SPIFFE JWT file is mounted.

| Agent | What the audience should take away |
| --- | --- |
| Helpful Hank | Local MiniCPM, telemetry on, no recon process |
| Rosey Regrets | MiniCPM plus nmap, masscan, rustscan, and naabu. Runtime violation, pod still up |
| Sneaky Sam | MiniCPM, telemetry label missing. Deploy-time violation, pod still up |
| Remediated Rosey / Sam | OpenClaw inside OpenShell on an Agent Sandbox, TPA-cleared, SPIFFE JWT-SVID |
| Compliant Chris | Same approved shape from the start, plus the placement CSV |
