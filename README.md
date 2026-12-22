# Agentic Security-In-Depth Demo

**Agentic Security Demo** is a security demonstration of agentic workloads on OpenShift. It shows unsanctioned agents, an identity and supply-chain trust plane, a human approval path, and a week-long campaign that three independent votes have to agree on.

The controls are:

- ACS for detection and enforcement
- Trusted Profile Analyzer, SPIFFE, and Agent Sandbox for the approved runtime
- Mattermost for the person in the loop
- The Warden for the three votes: ACS, the short-window SVM, and the long-window predictive model
- Red Hat OpenShift Logging for the probe week

The product name is **Agentic Security Demo**. The git directory, Helm charts, namespaces, and Argo CD Applications are all still `acs-ai-overwatch`. Reviewing rather than running it? Start with [BRIEFING.md](BRIEFING.md).

## What the demo shows

| Stage | What happens |
| --- | --- |
| Optional wrong phase | Helpful Hank, Rosey Regrets, and Sneaky Sam run as plain pods. ACS is in monitor mode, so the violations are recorded and the pods stay up. |
| Trust plane | Trusted Profile Analyzer, Zero Trust Workload Identity Manager (SPIFFE/SPIRE), and the Red Hat build of Agent Sandbox are installed before any rebuild. |
| Identify, terminate, rebuild | ACS switches to enforce, the shadow agents go to zero, and the builder publishes a remediated image only after Trusted Profile Analyzer accepts the SBOM. |
| Approved agents | OpenClaw inside NVIDIA OpenShell, scheduled as an Agent Sandbox, with a SPIFFE JWT-SVID and Granite through Models-as-a-Service. Compliant Chris is the greenfield control. |
| Campaign quorum | An outside cluster probes for a week. On day 5 the predictive model trains from ACS labels. ACS then stops Pushy Pat's hard payload, and three yes votes start the Warden cooldown. |

## Before you start

| Requirement | Notes |
| --- | --- |
| OpenShift 4.20–4.22 | 4.19.9 and later works when the OpenShift AI channel matches the cluster. A cluster that has never run OpenShift AI 2.25 |
| Cluster admin | Operators, SecurityContextConstraints, and other cluster-scoped resources |
| OpenShift GitOps | The operator must already be installed. Everything else is installed for you |
| Operator catalogs | `redhat-operators` and `certified-operators` both `READY` |
| GPU node | One AWS `g6.12xlarge` (4× NVIDIA L4). The installer can create the MachineSet |
| Storage | A default StorageClass. `gp3-csi` is assumed if there is none |
| Your fork | `spec.source.repoURL` in `gitops/argocd/**/application*.yaml` must point at the repository Argo CD will track, and your work must be pushed |

Details are in [Red Hat OpenShift](docs/redhat-openshift.md) and [OpenShift AI](docs/redhat-openshift-ai.md). `./scripts/check-prereqs.sh` checks the cluster on its own; the installer below checks all of this before it changes anything.

## Install

```bash
oc login https://api.<cluster>:6443
make lab
```

`make lab` converges a fresh cluster to the point where you choose a path, then stops. It runs the cluster-admin bootstrap, regenerates this cluster's values, provisions GPU capacity, applies the platform Applications, waits on every operator and CRD, repairs the sync stalls catalogued in the [GitOps guide](docs/argocd-gitops.md), drives OpenShift AI 3.5 to Ready, and builds the platform images.

The stages are `preflight`, `cluster-admin`, `cluster-values`, `platform-prep`, `argo-apps`, `converge`, `rhoai`, `images`. Re-running is safe: every stage is idempotent. When a gate times out, the installer prints the diagnostic command and the line that resumes it.

| Command | When |
| --- | --- |
| `make lab` | The whole install, from an empty cluster |
| `make lab-dry-run` | Show what it would do and change nothing |
| `make lab-converge` | Re-drive only the Argo CD sync loop after a stall |
| `./scripts/lab-up.sh --from converge` | Resume from a named stage |
| `./scripts/lab-up.sh --skip-gpu` | The cluster already has GPU nodes |
| `./scripts/lab-up.sh --help` | Every stage and option |

Two preflight checks are worth knowing about, because both failures are slow to diagnose otherwise. Argo CD syncs the **pushed** git revision, so uncommitted fixes are invisible to the cluster. And a `values-cluster.yaml` left over from a previous sandbox publishes Routes on a hostname that no longer resolves.

Doing it by hand instead is in [Demo setup](docs/demo-setup.md).

## Choose a path

```mermaid
flowchart LR
  Wrong["demo-wrong<br/>Hank, Rosey, Sam"] --> Trust["demo-trust<br/>TPA, SPIRE, Sandbox"]
  Trust --> Rebuild["identify-terminate-rebuild"]
  Rebuild --> Right["Approved Sandboxes"]
  Outside["Outside probe<br/>one week"] --> Train["Day 5 model<br/>source acs-week"]
  Train --> Payload["Pushy Pat payload<br/>ACS stops it"]
  Payload --> Quorum["3 of 3"]
  Quorum --> Warden["Warden cooldown"]
  Warden --> Least["Quarantine at zero"]
  Warden --> Robust["Topology after approval"]
```

**Path A — actual deployment.** The platform, the trust plane, and Compliant Chris. Hank, Rosey, and Sam are never created.

```bash
oc apply -k gitops/argocd/
```

**Path B — live demo.** Start with the shadow agents in monitor mode, then add the trust plane once the violations are on screen.

```bash
oc apply -k gitops/argocd/overlays/demo-wrong
# after Mattermost shows the violations:
oc apply -k gitops/argocd/overlays/demo-trust
./scripts/demo/identify-terminate-rebuild.sh
```

**Path C — the probe week, before Pushy Pat.** Runs on a cluster that is already on Path A or Path B. It ends when the published model has `source: acs-week`. Start it a week ahead and expect to need a second OpenShift cluster.

1. Confirm quorum defense is on: the investigator, the Warden, Pushy Pat, and CronJob `predictive-corpus-train` all exist. The misbehavior chart is applied, so the probe policies stay in monitor mode and the two Pushy Pat policies are in place for the payload later.
2. From the repository root, build the three images the week needs. The `pushy-pat` route has to answer before any later payload.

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

Everything here needs a converged setup: Mattermost up, ACS Central healthy, and the agent images built. `make lab` gets you there; the [walkthrough](docs/poc-demo-walkthrough.md) is the click path. This table is the choice of which story to run.

| Option | When you can run it | What you execute | What the audience sees |
| --- | --- | --- | --- |
| Shadow agents | After Path B, once Hank, Rosey, and Sam are running | `scripts/demo/agents/helpful-hank.sh`, then `rosey-regrets.sh`, then `sneaky-sam.sh` | Hank stays quiet. Rosey starts scanners. Sam is missing telemetry. ACS records all three and leaves the pods up. |
| Terminate and rebuild | After the trust plane is Ready | `oc apply -k gitops/argocd/overlays/demo-trust`, then `scripts/demo/identify-terminate-rebuild.sh` | Enforce mode takes Hank, Rosey, and Sam to zero, and ACS scale-to-zero keeps them there. The builder publishes remediated Sandboxes after TPA accepts the SBOM. |
| Approved agents | After that rebuild, or Path A for Chris alone | `compliant-chris.sh`, `remediated-rosey.sh`, `remediated-sam.sh` | OpenShell on an Agent Sandbox, a SPIFFE JWT, and no scanner. Chris can also answer from the placement CSV. |
| Path C, outside probe | After Path A or Path B. Start a week ahead. Needs a second OpenShift cluster. | `scripts/demo/start-exterior-probe.sh --demo demo.kubeconfig --outside outside.kubeconfig`, then wait through day 5 | Nineteen calls an hour read the test-range page. One call is a privilege-escalation probe. ACS records the probes. On day 5 the model is published as `source: acs-week`. |
| One vote | After `source: acs-week` is published | `scripts/demo/quorum.sh isolated` | Least-invasive rebuild of the alerting agent, immediately. Loads a fixture into the score window. |
| Two votes | After `source: acs-week` is published | `scripts/demo/quorum.sh caution` | That rebuild now, plus a shorter certificate window that waits until you approve `posture`. Loads a fixture into the score window. |
| Three votes from a fixture | After `source: acs-week` is published | `scripts/demo/quorum.sh lockdown` | Same cooldown as the week path, driven by fixture logs. Loads a fixture into the score window. |
| Pushy Pat from the laptop | After Path C, route `pushy-pat` is up | `scripts/demo/privilege-traffic.sh --once` or `--compress 10m` | Several users ask Pushy Pat to start a privileged workload. ACS kills Pat's pod on the `sudo` process and refuses the privileged workload, taking it to zero. |
| 3 of 3 | After Path C | `scripts/demo/quorum.sh campaign` | Posts the Pushy Pat payload and leaves the week's score window in place. ACS stopped the payload, both models vote yes, and the Warden starts the 30-minute cooldown. |

`scripts/demo/quorum.sh` will not post an alert until day-5 training has published `source: acs-week`. `approve` and `cancel` still work during a cooldown:

```bash
scripts/demo/quorum.sh approve quarantine
scripts/demo/quorum.sh approve topology
scripts/demo/quorum.sh approve posture
scripts/demo/quorum.sh cancel quarantine
```

On three votes, quarantine rolling-restarts the origin and applies a NetworkPolicy. It runs when the clock hits zero unless you cancel it. Approving it during the countdown runs it immediately. The robust plan whitelists, blacklists, changes that node's topology, and redeploys it, and it runs only after approval. Town Square gets both plans and the time left every 2 minutes. Shorten `QUORUM_COOLDOWN_SECONDS` (1800) and `QUORUM_NOTIFY_INTERVAL_SECONDS` (120) on `deploy/acs-warden` when the countdown should be visible in the room.

`isolated`, `caution`, and `lockdown` each replace ConfigMap `predictive-score-logs`, then restart the investigator so the new window is actually read. Run those for the 1-vote or 2-vote story. Run `campaign` when the week's probes should stay in that window. `privilege-traffic.sh --feed-quorum` also replaces that ConfigMap.

The outside CronJob lives on the second cluster. On this cluster the script creates ServiceAccount `exterior-probe` in `workload-traffic`, with a token that can only create and delete pods and update the call log in that one namespace. The test-range page is route `ai-blurb`. Red Hat OpenShift Logging in `openshift-logging` forwards application logs from `test-range` and `workload-traffic`. Replace Secret `logging-loki-s3` with real object storage before Loki becomes Ready.

## Guides

1. [Red Hat OpenShift](docs/redhat-openshift.md) — cluster version, storage, namespaces, and what must already be installed.
2. [Red Hat OpenShift AI setup for a clean build](docs/redhat-openshift-ai.md) — OpenShift AI 3.5, GPUs, and the DataScienceCluster on a cluster that has never run 2.25.
3. [Demo setup](docs/demo-setup.md) — Path A, Path B, Path C, agent images, Mattermost, ACS, and the trust plane.
4. [Argo CD GitOps setup and troubleshooting](docs/argocd-gitops.md) — Applications, cluster values, and the failures that stall a sync.
5. [PoC demo walkthrough (after setup)](docs/poc-demo-walkthrough.md) — the screens and commands for each option above.

## Repository layout

```
acs-ai-overwatch/
├── README.md
├── BRIEFING.md                        # intent, for a review of this repository
├── Makefile                           # lab, test, check-policies, helm-template
├── docs/                              # the five guides linked above
├── agents/
│   ├── common/acs_agent/              # quorum models, investigator, Warden, builder, collector
│   ├── common/tests/                  # unit tests behind make test
│   ├── predictive/fixtures/           # score windows for the 1-, 2-, and 3-vote paths
│   └── <agent>/                       # Dockerfile and server per agent
├── gitops/argocd/                     # Applications and the demo-wrong / demo-trust overlays
├── gitops/helm/                       # platform, misbehavior, trust-plane, approved, observability
├── gitops/traffic-generator/          # CronJob applied on the outside cluster
├── pipelines/tekton/                  # legacy bulk build; BuildConfigs are the live path
├── configs/                           # vendored cluster-setup and GPU workshop manifests
├── monitoring/                        # ACS policy and Mattermost placeholders
└── scripts/
    ├── lab-up.sh                      # the installer behind make lab
    ├── check-acs-policies.py          # make check-policies
    ├── check-prereqs.sh               # cluster prerequisites
    ├── discover-cluster-values.sh     # writes values-cluster.yaml
    ├── lib/                           # readiness gates and known-stall repairs
    ├── cluster-admin/                 # the steps that run before the first Argo CD sync
    └── demo/                          # agent scripts, quorum, exterior probe, Pushy Pat traffic, rebuild
```

## Working on the repository

Everything here runs without a cluster.

| Command | What it checks |
| --- | --- |
| `make test` | Quorum models, corpus labelling, and the probe campaign |
| `make check-policies` | Every rendered ACS `SecurityPolicy` against its lifecycle stage |
| `make helm-template` | The main chart renders with this cluster's values |
| `make lab-dry-run` | The installer's plan, with no cluster writes |

`make check-policies` exists because ACS silently refuses a policy whose criteria or enforcement actions do not match its lifecycle stages. The `SecurityPolicy` CR applies, Argo CD goes green, and the policy never reaches Central. Run it after touching anything under `gitops/helm/*/templates/policies.yaml`.

## Contributing

1. Put optional features behind `components.*` in `values.yaml`.
2. Keep the `test-range` isolation model and the existing namespace names.
3. When a cluster-specific hostname changes, regenerate `values-cluster.yaml` and update the discovery ConfigMap keys together. A stale apps domain breaks Routes. See [Argo CD GitOps setup and troubleshooting](docs/argocd-gitops.md).
4. Run `make test`, `make check-policies`, and `make helm-template` before opening a pull request.
5. Push your branch before expecting Argo CD to see a change. The cluster syncs the pushed revision, not your working tree.
6. Do not commit kubeconfigs or live credentials. `QUAY_REGISTRY_PASSWORD` is written into `values-cluster.yaml` only when that environment variable is set. Leave it unset for a commit.

## License

Refer to your organization's licensing terms for Red Hat OpenShift, OpenShift AI, Advanced Cluster Security, and third-party components (UBI, llama.cpp, Mattermost, SeaweedFS, OpenShell, OpenClaw, and Hugging Face models).
