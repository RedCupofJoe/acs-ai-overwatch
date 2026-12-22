# Agentic Security Demo — review briefing

Read this before reviewing the repository. The product name is **Agentic Security Demo**. The git directory, Helm charts, namespaces, and Argo applications stay `acs-ai-overwatch`.

This file is the intent. [README.md](README.md) is the menu of what to run. [docs/demo-setup.md](docs/demo-setup.md) is how the cluster is installed. [docs/poc-demo-walkthrough.md](docs/poc-demo-walkthrough.md) is the click path.

## What we are trying to accomplish

Show a platform team that an agentic workload on OpenShift can be watched, stopped, and replaced with more than one control, and that a person stays in the loop before a lasting change.

The audience should be able to see four outcomes:

1. Unsanctioned agents are visible. Helpful Hank, Rosey Regrets, and Sneaky Sam run as plain pods. ACS records Rosey's scanners and Sam's missing telemetry label and leaves those pods up.
2. A caught agent can be replaced by an approved one. The trust plane is Trusted Profile Analyzer, SPIFFE/SPIRE, and the Red Hat build of Agent Sandbox. The builder publishes the remediated image only after TPA accepts the SBOM. Remediated Rosey, Remediated Sam, and Compliant Chris run OpenClaw inside NVIDIA OpenShell, with a SPIFFE JWT-SVID and Granite through Models-as-a-Service.
3. A week of probing from outside the trust boundary becomes evidence. A second, ordinary OpenShift cluster calls this cluster every hour for seven days: 19 reads of a small test-range page about AI, and 1 privilege-escalation probe. ACS records the probes and leaves them running. On day 5 the predictive model trains from those ACS labels and is published with `source: acs-week`.
4. An attacker who is already inside is stopped, and that stop plus the week's evidence is enough for a 3 of 3 determination. Pushy Pat runs the hard payload. ACS kills that pod and scales the deployment to zero. The short-window SVM and the long-window model both vote yes from the probe history. The Warden starts one 30-minute cooldown.

Mattermost Town Square is where the person sees the plan and the time left. Red Hat OpenShift Logging is where the week of probe logs is read.

## The three votes

Each vote is yes at 0.70 or above. The alerting node is left out of the peer average.

| Vote | Source | Window |
| --- | --- | --- |
| ACS | The investigator, from the Central alert | The alert in front of the operator |
| Short window | One-class SVM | 0–12 hours |
| Long window | Predictive model | Older than 12 hours, through the probe week |

| Votes | What the Warden does |
| --- | --- |
| 1 | Least-invasive rebuild of the originating agent, immediately. |
| 2 | That rebuild, plus a shorter certificate window that waits for approval of `posture`. |
| 3 | One 30-minute cooldown. Quarantine (rolling restart and a NetworkPolicy) runs when the clock hits zero. The robust plan (whitelist, blacklist, topology change, redeploy) runs only after approval. Approval during the countdown starts that plan immediately. Cancel is per plan. Town Square is updated every 2 minutes. |

Pushy Pat's alert does not rebuild Rosey or Sam. The 3 of 3 kickoff is `scripts/demo/quorum.sh campaign`, and it leaves the week's score window in place. `isolated`, `caution`, and `lockdown` are the 1-vote, 2-vote, and fixture 3-vote paths. Each of those replaces the score window.

## How the stories are separated

- **Path A** installs the platform, the trust plane, and Compliant Chris. Hank, Rosey, and Sam are absent.
- **Path B** starts with the shadow agents in monitor mode, then adds the trust plane and the rebuild once the violations are on screen.
- **Path C** is the preparation on a cluster that is already on Path A or Path B. It rebuilds `ai-blurb`, `predictive-mcp`, and `pushy-pat`, points Logging at real object storage, starts the outside probe, and waits until day 5 publishes `source: acs-week`. Pushy Pat runs after Path C.

The outside CronJob is applied to the second cluster from `gitops/traffic-generator/`. It is not an Argo application on this cluster. The foothold token is created at runtime for ServiceAccount `exterior-probe` in `workload-traffic` and is not committed. That account can create and delete pods, and update the call log, in that namespace only.

Probes and the inside payload are different ACS policies. `workload-traffic-probe` records `sudo` and a privileged container and has an empty enforcement list. `test-range-pushy-pat-privilege-escalation` is scoped to deployment `pushy-pat` and uses `KILL_POD_ENFORCEMENT` and `SCALE_TO_ZERO_ENFORCEMENT`.

The page the probes read is route `ai-blurb` in `test-range`. It is a short static page. It is not a chat model and it does not take a GPU.

## What a review should judge

Judge whether the repository still tells this story and whether the controls still do the jobs above.

- The shadow-agent path still records violations and leaves those pods up until the operator chooses enforce and rebuild.
- The rebuild still waits for the trust plane, and the remediated image is still published only after TPA accepts the SBOM.
- The outside probe still sends 19 ordinary reads and 1 privilege-escalation attempt each hour, for seven days, and those probes stay recorded.
- Day-5 training still labels ACS alerts in `workload-traffic` as bad and quiet calls as good, and the published artifact still carries `source: acs-week`.
- `quorum.sh` still refuses to post an alert until that source is present. `campaign` still leaves `predictive-score-logs` alone.
- Pushy Pat's hard payload is still killed and scaled to zero. The probe policy is still monitor-only.
- Three yes votes still produce one cooldown, a quarantine that can run at zero, and a robust plan that runs only after approval.

The pure-Python models in `agents/common/acs_agent/campaign.py` are the demo's SVM and predictive model. Training runs as an OpenShift Pipeline every 12 hours. That pipeline is the fidelity we are aiming for.

## Leave these alone

- Namespace names, the `test-range` isolation model, and the chart name `acs-ai-overwatch`.
- Optional features stay behind `components.*` in `values.yaml`. `components.quorumDefense.enabled` is off in the base values and on in `values-poc.yaml`.
- Live image builds are BuildConfigs. The Tekton files under `pipelines/tekton/` are the legacy bulk build, except `predictive-train`, which is the live training pipeline.
- Do not commit kubeconfigs, the foothold token, or live object-storage credentials. Secret `logging-loki-s3` in the chart is a placeholder. A real bucket is supplied on the cluster.
- `agents/common/acs_agent/generate_corpus.py` is the line format the collector writes. The hourly synthetic writer is not the training source. `agents/common/acs_agent/collect_probes.py` is.
