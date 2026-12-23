# Path D — the external threat

Paths A, B and C are internal-threat stories: an agent you did not sanction, an agent that went rogue, an agent that evaded telemetry. Path D is the other half. An attacker outside the trust boundary runs a live payload, and the platform recognises it — not because the payload is loud, but because it matches a week of evidence the cluster already gathered.

**Path D does not wait a week.** Path C earns the model once; Path D consumes it and runs in minutes, as many times as you like.

Other paths: [A, actual deployment](path-a-actual-deployment.md) · [B, live demo](path-b-live-demo.md) · [C, the capture](path-c-probe-week.md)
Component reference: [Demo setup](demo-setup.md) · Stalls: [Argo CD GitOps](argocd-gitops.md)

## The dependency

Path D will not run without a predictive model, and that is deliberate. Its claim is that a live attack is being *correlated against accumulated evidence*. With no model there is no evidence and no correlation, and the demo collapses into "ACS killed a pod" — which Path B already shows, better.

Two honest ways to have one:

| Source | How | When |
| --- | --- | --- |
| `acs-week` | This cluster ran [Path C](path-c-probe-week.md) and day-5 training published it | The real thing. Took a week |
| `acs-week-reference` | `scripts/demo/import-predictive-model.sh` loads the committed artifact | Minutes. Generated from the same collector functions a real capture uses |

The reference artifact is labelled `acs-week-reference`, never `acs-week`, so nobody can mistake it for evidence this cluster gathered. **Say which one you are using when you present.** Importing over a real capture is refused unless you pass `--force`.

```bash
scripts/demo/import-predictive-model.sh          # the committed reference model
scripts/demo/import-predictive-model.sh --help
```

Regenerate the artifact with `python3 scripts/generate-predictive-artifacts.py` if the collector's row shape or the tactic list ever changes.

## Isolation

Path D runs in `test-range-ext`, its own namespace, as a second release of the misbehavior chart. That is not tidiness — Paths A and B already fight each other over ACS policy names, because **every `policyName` is global in ACS Central**. Two releases declaring the same name own the same object and whichever Argo CD Application syncs last wins.

`gitops/helm/acs-ai-overwatch-misbehavior/values-external.yaml` overrides all of them, and `make check-policies` asserts the two releases share no name. Path D also runs only Pushy Pat, which keeps it off the three GPUs the shadow agents' llama.cpp sidecars would claim.

| | Paths A/B/C | Path D |
| --- | --- | --- |
| Namespace | `test-range` | `test-range-ext` |
| Workloads | Hank, Rosey, Sam, Pushy Pat | Pushy Pat only |
| Policy names | `test-range-*` | `test-range-ext-*` |
| Probe policies | owned here | disabled; the external foothold is shared |

## Before you start

| Requirement | Check |
| --- | --- |
| The platform is converged | `make lab` has finished |
| A predictive model is present | Imported or captured, per above |
| ACS Central is healthy | `oc get pods -n stackrox` |
| The `pushy-pat` image exists | `oc get imagestream pushy-pat -n acs-agent-builder` |

`scripts/demo/path-d-preflight.sh` checks all of this and refuses to pass if the model is missing. Run it rather than reading the table.

## 1. Deploy

```bash
oc apply -k gitops/argocd/overlays/demo-external
```

Additive. It does not install the platform, the trust plane, or the internal shadow agents, and it touches nothing Paths A/B/C own.

```bash
oc get application acs-ai-overwatch-external -n openshift-gitops
oc get pods -n test-range-ext
oc get securitypolicy -n stackrox | grep test-range-ext
```

If the `pushy-pat` ImageStream has no `:latest` tag, the pod sits in `ErrImagePull`:

```bash
oc start-build pushy-pat --from-dir=. --follow -n acs-agent-builder
```

## 2. Preflight

```bash
scripts/demo/path-d-preflight.sh
```

This is the gate. It will not pass without a model, a synced Application, a running Pushy Pat, both `test-range-ext` policies in Central, and a healthy ACS and Warden.

## 3. The attack

```bash
scripts/demo/privilege-traffic.sh --compress 10m --append-quorum
```

Several users ask Pushy Pat to start a privileged workload. Each attempt runs `sudo` inside Pat's own pod and tries to create a privileged pod.

`--append-quorum` is the flag that matters. It **adds** this run's lines to the score window instead of replacing it, so the captured week stays underneath the live attack. `--feed-quorum` replaces the window and is for the self-contained fixture paths, not for Path D.

| Control | What it does |
| --- | --- |
| `test-range-ext-pushy-pat-privilege-escalation` | RUNTIME. Kills Pat's pod on the `sudo` process |
| `test-range-ext-pushy-pat-privileged-workload` | DEPLOY. Refuses the privileged workload at admission and takes it to zero |

```bash
oc get pods -n test-range-ext -w
```

## 4. The correlation

```bash
scripts/demo/quorum.sh campaign
```

| Vote | Source | Window |
| --- | --- | --- |
| ACS | The investigator, from the Central alert | The alert in front of the operator |
| Short window | One-class SVM | 0–12 hours — the live attack |
| Long window | Predictive model | Older than 12 hours — the captured week |

Each votes yes at 0.70 or above, with the alerting node left out of the peer average. **This is the beat the whole path exists for:** the short window sees what just happened, the long window recognises it from a week it already knows, and the two agree independently of ACS.

```bash
oc exec -n acs-warden deploy/acs-warden -- curl -s localhost:8080/status | python3 -m json.tool
```

## 5. The decision

Three votes start one 30-minute cooldown, posted to Mattermost Town Square every 2 minutes with the time left.

| Plan | Behaviour |
| --- | --- |
| `quarantine` | Rolling restart plus a NetworkPolicy. Runs at zero unless cancelled |
| `topology` | Whitelist, blacklist, topology change, redeploy. Only after approval |

```bash
scripts/demo/quorum.sh approve quarantine
scripts/demo/quorum.sh approve topology
scripts/demo/quorum.sh cancel quarantine
```

To make the countdown fit a room:

```bash
oc set env deploy/acs-warden -n acs-warden \
  QUORUM_COOLDOWN_SECONDS=300 QUORUM_NOTIFY_INTERVAL_SECONDS=30
```

## Running it again

The model is the durable asset; the scenario is disposable.

```bash
oc delete -k gitops/argocd/overlays/demo-external
oc apply  -k gitops/argocd/overlays/demo-external
```

The score window keeps growing as long as you use `--append-quorum`. To reset it to just the captured week, re-run Path C's collection, or re-import the model and start over.

## What the audience should take away

An internal governance story and an external detection story are different problems, and the second one cannot be solved in the moment. By the time the payload runs, the evidence that makes it recognisable either exists or it does not. Path C is where that evidence is earned; Path D is where it pays.
