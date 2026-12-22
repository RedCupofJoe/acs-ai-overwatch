# Agentic Security Demo

**Agentic Security Demo** is a security demonstration of agentic workloads on OpenShift. It shows unsanctioned agents, an identity and supply-chain trust plane, a human approval path, and a week-long campaign that three independent votes have to agree on.

The controls are:

- ACS for detection and enforcement
- Trusted Profile Analyzer, SPIFFE, and Agent Sandbox for the approved runtime
- Mattermost for the person in the loop
- The Warden for the three votes: ACS, the short-window SVM, and the long-window predictive model
- Red Hat OpenShift Logging for the probe week

The stage table is the scope. The options table is what to run. The repository directory is still `acs-ai-overwatch`. Reviewers start with [BRIEFING.md](BRIEFING.md).

| Stage | What happens |
| --- | --- |
| Optional wrong phase | Helpful Hank, Rosey Regrets, and Sneaky Sam run as plain pods. ACS is in monitor mode, so the violations are recorded and the pods stay up. |
| Trust plane | Trusted Profile Analyzer, Zero Trust Workload Identity Manager (SPIFFE/SPIRE), and the Red Hat build of Agent Sandbox are installed before any rebuild. |
| Identify, terminate, rebuild | ACS switches to enforce, the shadow pods are removed, and the builder publishes a remediated image only after Trusted Profile Analyzer accepts the SBOM. |
| Approved agents | OpenClaw inside NVIDIA OpenShell, scheduled as an Agent Sandbox, with a SPIFFE JWT-SVID and Granite through Models-as-a-Service. Compliant Chris is the greenfield control. |
| Campaign quorum | An outside cluster probes for a week. On day 5 the predictive model trains from ACS labels. ACS then stops Pushy Pat's hard payload, and three yes votes start the Warden cooldown. |

Read the guides in this order:

1. [Red Hat OpenShift](docs/redhat-openshift.md) — cluster version, storage, namespaces, and what must already be installed.
2. [Red Hat OpenShift AI setup for a clean build](docs/redhat-openshift-ai.md) — OpenShift AI 3.5, GPUs, and the DataScienceCluster on a cluster that has never run 2.25.
3. [Demo setup](docs/demo-setup.md) — Path A, Path B, Path C, agent images, Mattermost, ACS, and the trust plane.
4. [Argo CD GitOps setup and troubleshooting](docs/argocd-gitops.md) — Applications, cluster values, and the failures that stall a sync.
5. [PoC demo walkthrough (after setup)](docs/poc-demo-walkthrough.md) — the screens and commands for each option below.

```mermaid
flowchart LR
  Wrong["demo-wrong\nHank, Rosey, Sam"] --> Trust["demo-trust\nTPA, SPIRE, Sandbox"]
  Trust --> Rebuild["identify-terminate-rebuild"]
  Rebuild --> Right["Approved Sandboxes"]
  Outside["Outside probe\none week"] --> Train["Day 5 model\nsource acs-week"]
  Train --> Payload["Pushy Pat payload\nACS stops it"]
  Payload --> Quorum["3 of 3"]
  Quorum --> Warden["Warden cooldown"]
  Warden --> Least["Quarantine at zero"]
  Warden --> Robust["Topology after approval"]
```

Path A (`oc apply -k gitops/argocd/`) installs the platform, the trust plane, and Compliant Chris, and skips Hank, Rosey, and Sam. Path B starts with `overlays/demo-wrong` and adds `overlays/demo-trust` after the violations are on screen. The steps are in [Demo setup](docs/demo-setup.md).

**Path C — before Pushy Pat.** Run this on a cluster that is already on Path A or Path B. It ends when the published model has `source: acs-week`. Pushy Pat is the next story.

1. Confirm quorum defense is on. The investigator, the Warden, Pushy Pat, and CronJob `predictive-corpus-train` exist. The misbehavior chart is applied, so probes stay in monitor mode and the Pushy Pat policy is the one that will kill the payload later.
2. From the repository root, rebuild the three images the week needs. The `pushy-pat` route has to answer before any later payload.

   ```bash
   oc start-build ai-blurb --from-dir=. --follow -n acs-agent-builder
   oc start-build predictive-mcp --from-dir=. --follow -n acs-agent-builder
   oc start-build pushy-pat --from-dir=. --follow -n acs-agent-builder
   ```

3. Replace Secret `logging-loki-s3` in `openshift-logging` with real object storage so the logging view can show the week. `oc logs` still works before that secret is real.
4. Start the outside probe. The second cluster is an ordinary OpenShift cluster. The script creates the foothold token in `workload-traffic`, deploys route `ai-blurb`, and starts the hourly CronJob on the outside cluster.

   ```bash
   scripts/demo/start-exterior-probe.sh --demo demo.kubeconfig --outside outside.kubeconfig
   ```

5. Leave that CronJob running. Each hour is 19 reads of the AI page and 1 privilege-escalation probe. ACS records the probes and leaves them running.
6. On day 5, `predictive-corpus-train` labels those calls from ACS alerts and starts `predictive-train`. Path C is finished when ConfigMap `predictive-model` in `acs-investigator` has `source: acs-week`.

## Demo options

Setup has to be converged before any of these: Mattermost is up, ACS Central is healthy, and the agent images exist. The [walkthrough](docs/poc-demo-walkthrough.md) is the click path. This table is the choice of which story to run.

| Option | When you can run it | What you execute | What the audience sees |
| --- | --- | --- | --- |
| Shadow agents | Same day, this cluster | `scripts/demo/agents/helpful-hank.sh`, then `rosey-regrets.sh`, then `sneaky-sam.sh` | Hank stays quiet. Rosey starts scanners. Sam is missing telemetry. ACS records all three and leaves the pods up. |
| Terminate and rebuild | After the trust plane is Ready | `oc apply -k gitops/argocd/overlays/demo-trust`, then `scripts/demo/identify-terminate-rebuild.sh` | Enforce mode removes Rosey and Sam and scales Hank to zero. The builder publishes remediated Sandboxes after TPA accepts the SBOM. |
| Approved agents | After that rebuild, or Path A for Chris alone | `compliant-chris.sh`, `remediated-rosey.sh`, `remediated-sam.sh` | OpenShell on an Agent Sandbox, a SPIFFE JWT, and no scanner. Chris can also answer from the placement CSV. |
| Path C, outside probe | After Path A or Path B. Start a week ahead. Needs a second OpenShift cluster. | `scripts/demo/start-exterior-probe.sh --demo demo.kubeconfig --outside outside.kubeconfig`, then wait through day 5 | Nineteen calls an hour read the test-range page. One call is a privilege-escalation probe. ACS records the probes. On day 5 the model is published as `source: acs-week`. |
| One vote | After `source: acs-week` is published | `scripts/demo/quorum.sh isolated` | Least-invasive rebuild of the alerting agent, immediately. Loads a fixture into the score window. |
| Two votes | After `source: acs-week` is published | `scripts/demo/quorum.sh caution` | That rebuild now, plus a shorter certificate window that waits until you approve `posture`. Loads a fixture into the score window. |
| Three votes from a fixture | After `source: acs-week` is published | `scripts/demo/quorum.sh lockdown` | Same cooldown as the week path, driven by fixture logs. Loads a fixture into the score window. |
| Pushy Pat from the laptop | After Path C, route `pushy-pat` is up | `scripts/demo/privilege-traffic.sh --once` or `--compress 10m` | Several users ask Pushy Pat to start a privileged workload. ACS kills that pod and scales the deployment to zero. |
| 3 of 3 | After Path C | `scripts/demo/quorum.sh campaign` | Posts the Pushy Pat payload and leaves the week's score window in place. ACS stopped the payload, both models vote yes, and the Warden starts the 30-minute cooldown. |

`scripts/demo/quorum.sh` will not post an alert until day-5 training has published `source: acs-week`. `approve` and `cancel` still work during a cooldown:

```bash
scripts/demo/quorum.sh approve quarantine
scripts/demo/quorum.sh approve topology
scripts/demo/quorum.sh approve posture
scripts/demo/quorum.sh cancel quarantine
```

On three votes, quarantine rolling-restarts the origin and applies a NetworkPolicy. It runs when the clock hits zero unless you cancel it. Approving it during the countdown runs it immediately. The robust plan whitelists, blacklists, changes that node's topology, and redeploys it, and it runs only after approval. Town Square gets both plans and the time left every 2 minutes. Shorten `QUORUM_COOLDOWN_SECONDS` (1800) and `QUORUM_NOTIFY_INTERVAL_SECONDS` (120) on `deploy/acs-warden` when the countdown should be visible in the room.

`isolated`, `caution`, and `lockdown` each replace ConfigMap `predictive-score-logs`. Run those when you want the 1-vote or 2-vote story. Run `campaign` when the week's probes should stay in that window. `privilege-traffic.sh --feed-quorum` also replaces that ConfigMap.

The outside CronJob lives on the second cluster. On this cluster the script creates ServiceAccount `exterior-probe` in `workload-traffic` and a token that can only create and delete pods there. The test-range page is route `ai-blurb`. Red Hat OpenShift Logging in `openshift-logging` forwards application logs from `test-range` and `workload-traffic`. Replace Secret `logging-loki-s3` with real object storage before Loki becomes Ready. Rebuild the `ai-blurb` and `predictive-mcp` images before the route serves and before the day-5 job runs.

## Repository layout

```
acs-ai-overwatch/
├── README.md
├── BRIEFING.md                        # intent for a review of this repository
├── docs/                              # the five guides linked above
├── agents/                            # Hank, Rosey, Sam, Chris, Pushy Pat, the AI blurb, investigator, Warden, builder, console
├── gitops/argocd/                     # Applications and overlays
├── gitops/helm/                       # platform, misbehavior, trust-plane, approved, observability
├── gitops/traffic-generator/          # CronJob applied on the outside cluster
├── pipelines/tekton/                  # legacy bulk build; BuildConfigs are the live path
└── scripts/
    ├── cluster-admin/                 # run before the first Argo CD sync
    └── demo/                          # agent scripts, quorum, the exterior probe, Pushy Pat traffic, rebuild
```

## Contributing

1. Put optional features behind `components.*` in `values.yaml`.
2. Keep the `test-range` isolation model and the existing namespace names.
3. When a cluster-specific hostname changes, regenerate `values-cluster.yaml` and update the discovery ConfigMap keys together. A stale apps domain breaks Routes. See [Argo CD GitOps setup and troubleshooting](docs/argocd-gitops.md).
4. Run `helm template` before opening a pull request. The commands are in the GitOps guide.
5. Do not commit kubeconfigs or live credentials. `QUAY_REGISTRY_PASSWORD` is written into `values-cluster.yaml` only when that environment variable is set. Leave it unset for a commit.

## License

Refer to your organization's licensing terms for Red Hat OpenShift, OpenShift AI, Advanced Cluster Security, and third-party components (UBI, llama.cpp, Mattermost, SeaweedFS, OpenShell, OpenClaw, and Hugging Face models).
