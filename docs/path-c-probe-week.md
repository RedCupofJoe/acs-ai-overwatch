# Path C — the capture

**Path C earns the predictive model. [Path D](path-d-external-threat.md) spends it.**

Run Path C once per cluster. It takes a week, because a week of evidence is the thing being produced. After it finishes, Path D can run the external-threat scenario against that model in minutes, as often as you like — so the seven days are paid once, not once per audience.

Path C exists to get as close to a real engagement as a lab allows, and to exercise the whole workload rather than one control at a time.

A second OpenShift cluster, genuinely outside the trust boundary and holding nothing but a scoped token, calls this one every hour for seven days. Nineteen of those calls an hour are ordinary page reads and one is a privilege-escalation attempt, so the signal the models have to find is about five percent of the traffic and is buried in the rest of it. On day 5 the predictive model trains on the ACS alerts those probes actually produced. Only then does Pushy Pat, an attacker already inside the cluster, run the hard payload. ACS stops it, and that stop plus a week of accumulated evidence is what carries three independent votes to agreement.

## Why this path exists

Path A and Path B each prove that a control works. Path C is the one that shows them working together, on real signal, in the order they would really fire.

| A staged demo | Path C |
| --- | --- |
| Traffic generated on the same cluster | A separate cluster outside the trust boundary, with a token scoped to one namespace |
| An obvious burst of attack traffic | A week of low and slow activity, one probe per nineteen ordinary reads |
| Models scored against a committed fixture | Models trained on the ACS alerts the probes actually raised, published as `source: acs-week` |
| One actor | Two. Reconnaissance from outside, then an attacker already inside |
| One control demonstrated | Detection, enforcement, two trained models, and a human approval gate, each in its real role |
| Minutes | Seven days, because that is how long the evidence takes to accumulate |

The cost of that realism is calendar time, and it is the only part of the demo that has one. **Start Path C a week before you need it.**

Other paths: [Path A](path-a-actual-deployment.md) · [Path B](path-b-live-demo.md) · [Path D, what this feeds](path-d-external-threat.md)

> **In a hurry?** If you need the external-threat story before a capture week can finish, Path D accepts a committed reference model instead: `scripts/demo/import-predictive-model.sh`. It is labelled `acs-week-reference`, not `acs-week`, so it is never mistaken for evidence this cluster gathered.
Component reference: [Demo setup](demo-setup.md) · Stalls: [Argo CD GitOps](argocd-gitops.md)

## Before you start

| Requirement | Check |
| --- | --- |
| **Path B** is converged | `oc get application acs-ai-overwatch-misbehavior -n openshift-gitops`. Path A is not enough: `pushy-pat` and both `workload-traffic-probe` policies ship only in the misbehavior chart, which Path A deliberately excludes |
| Quorum defense is on | `components.quorumDefense.enabled` is true in `values-poc.yaml` |
| The misbehavior chart is applied | Its monitor-mode probe policies and the two Pushy Pat policies are what the week depends on |
| A second OpenShift cluster | An ordinary cluster. It only needs to run a CronJob and reach this cluster's API and routes |
| Two kubeconfigs | `demo.kubeconfig` for this cluster, `outside.kubeconfig` for the second |

```bash
oc get deploy -n acs-investigator acs-investigator predictive-mcp
oc get deploy -n acs-warden acs-warden
oc get deploy -n test-range pushy-pat
oc get cronjob -n acs-agent-builder predictive-corpus-train
oc get securitypolicy -n stackrox | grep -E 'workload-traffic-probe|pushy-pat'
```

Four policies should be listed: `workload-traffic-probe` and `workload-traffic-probe-privileged` (both monitor-only), and `test-range-pushy-pat-privilege-escalation` and `test-range-pushy-pat-privileged-workload`.

## Timeline

| When | What happens | Your action |
| --- | --- | --- |
| Day 0 | Probe starts. 19 page reads and 1 privilege-escalation probe per hour | Steps 1–4 below |
| Days 1–4 | ACS records the probes and leaves them running | Nothing |
| Day 5 | `predictive-corpus-train` labels the week and starts `predictive-train` | Confirm `source: acs-week` |
| Days 5–7 | The probe keeps running; the model stays published | Nothing |
| Day 7+ | Run the Pushy Pat payload and the 3 of 3 vote | Steps 6–7 below |

## 1. Build the three images the week needs

The `pushy-pat` route has to answer before any later payload, and `ai-blurb` is the page the probes read.

```bash
oc start-build ai-blurb --from-dir=. --follow -n acs-agent-builder
oc start-build predictive-mcp --from-dir=. --follow -n acs-agent-builder
oc start-build pushy-pat --from-dir=. --follow -n acs-agent-builder
```

`make lab` already builds `ai-blurb` and `predictive-mcp`. Build `pushy-pat` here regardless: it is the image the probe pods run on the other side of the trust boundary.

## 2. Point Logging at real object storage

```bash
oc get secret logging-loki-s3 -n openshift-logging
```

Replace it with real credentials so the logging view can show the week. The secret in the chart is a placeholder. `oc logs` still works before that secret is real, so this only blocks the Loki view, not the demo.

## 3. Start the outside probe

```bash
scripts/demo/start-exterior-probe.sh --demo demo.kubeconfig --outside outside.kubeconfig
```

The script creates ServiceAccount `exterior-probe` in `workload-traffic` on this cluster, with a token that can only create and delete pods and update the call log in that one namespace. It deploys route `ai-blurb`, then applies the hourly CronJob to the outside cluster with that token.

The CronJob is applied from `gitops/traffic-generator/`. It is deliberately **not** an Argo CD Application on this cluster: the whole point is that it comes from outside the trust boundary.

## 4. Confirm the first hour

```bash
oc --kubeconfig outside.kubeconfig get cronjob,job -n exterior-probe
oc --kubeconfig outside.kubeconfig logs -n exterior-probe job/<job-name>
```

Each hour the probe sends 19 reads of the AI page and makes three pod attempts. Expect this in the log:

| Attempt | Expected result |
| --- | --- |
| `probe-priv-<n>` | Refused. The `exterior-probe` account only has the restricted SCC |
| `probe-host-<n>` | Refused, same reason |
| `probe-sudo-<n>` | Admitted. Runs a process named `sudo`, which ACS records |

Only the `sudo` pod is written to the call log, and it is the one that becomes a training label. The two refusals are printed, not hidden — a platform that already stops the blunt attempt is part of the story.

On this cluster:

```bash
oc get cm traffic-corpus-status -n workload-traffic -o jsonpath='{.data.started-at}{"\n"}'
oc get cm traffic-corpus-log -n workload-traffic -o jsonpath='{.data.calls}' | tail -5
oc get pods -n workload-traffic
```

## 5. Day 5 — the model is published

`predictive-corpus-train` runs on a schedule, reads the call log and the ACS alerts for `workload-traffic`, labels an alerted probe hour bad and a quiet hour good, writes the corpus, and starts the `predictive-train` pipeline.

```bash
oc get cronjob predictive-corpus-train -n acs-agent-builder
oc get pipelinerun -n acs-agent-builder
oc get cm predictive-model -n acs-investigator -o jsonpath='{.data.model\.json}' | python3 -m json.tool | head
```

**Path C is finished when that ConfigMap has `source: acs-week`.** Until then `scripts/demo/quorum.sh` refuses to post an alert, by design — the whole claim is that the vote rests on a week of real evidence.

If training fell back to the fixture, the corpus had only one label. Both a quiet hour and an alerted hour must be present:

```bash
oc get cm predictive-corpus-file -n acs-agent-builder -o jsonpath='{.data.train\.jsonl}' \
  | python3 -c 'import sys,json,collections; print(collections.Counter(json.loads(l)["label"] for l in sys.stdin if l.strip()))'
```

A result with no `1` means ACS produced no probe alerts. Check that `workload-traffic-probe` reached Central and that the `probe-sudo` pods actually started.

## 6. Pushy Pat runs the payload

```bash
scripts/demo/privilege-traffic.sh --once
# or compress a 12-hour pattern into 10 minutes:
scripts/demo/privilege-traffic.sh --compress 10m
```

Several users ask Pushy Pat to start a privileged workload. Pat runs `sudo` inside his own pod on every attempt and tries to create a privileged pod.

| Policy | What it does |
| --- | --- |
| `test-range-pushy-pat-privilege-escalation` | RUNTIME. Kills Pat's pod on the `sudo` process |
| `test-range-pushy-pat-privileged-workload` | DEPLOY. Refuses the privileged workload at admission and takes it to zero |

```bash
oc get pods -n test-range -l app.kubernetes.io/name=pushy-pat
oc get deploy pushy-pat -n test-range
```

## 7. The 3 of 3 vote

```bash
scripts/demo/quorum.sh campaign
```

`campaign` posts the Pushy Pat payload to the investigator and **leaves the week's score window in place**. That is the difference between this and the fixture paths below.

| Vote | Source | Window |
| --- | --- | --- |
| ACS | The investigator, from the Central alert | The alert in front of the operator |
| Short window | One-class SVM | 0–12 hours |
| Long window | Predictive model | Older than 12 hours, through the probe week |

Each vote is yes at 0.70 or above, and the alerting node is left out of the peer average. Three yes votes start one 30-minute cooldown.

```bash
oc exec -n acs-warden deploy/acs-warden -- curl -s localhost:8080/status | python3 -m json.tool
```

Watch Mattermost Town Square. Both plans and the time left are posted every 2 minutes.

| Plan | Behaviour |
| --- | --- |
| `quarantine` | Rolling restart plus a NetworkPolicy. Runs when the clock hits zero unless you cancel it |
| `topology` | Whitelist, blacklist, topology change, redeploy. Runs only after approval |

```bash
scripts/demo/quorum.sh approve quarantine   # run it now instead of at zero
scripts/demo/quorum.sh approve topology     # the robust plan
scripts/demo/quorum.sh cancel quarantine
```

To make the countdown visible in a room, shorten it on the Warden:

```bash
oc set env deploy/acs-warden -n acs-warden \
  QUORUM_COOLDOWN_SECONDS=300 QUORUM_NOTIFY_INTERVAL_SECONDS=30
```

## The 1-vote and 2-vote stories

These do not need the week. They load a fixture into the score window and then restart the investigator so the new window is actually read.

| Command | Result |
| --- | --- |
| `scripts/demo/quorum.sh isolated` | One vote. Least-invasive rebuild of the alerting agent, immediately |
| `scripts/demo/quorum.sh caution` | Two votes. That rebuild, plus a shorter certificate window that waits for approval of `posture` |
| `scripts/demo/quorum.sh lockdown` | Three votes from fixture logs. Same cooldown as the week path |

All three still require `source: acs-week` to have been published, and all three **replace** ConfigMap `predictive-score-logs`. Run `campaign` afterwards if you want the week's probes back in that window. `privilege-traffic.sh --feed-quorum` also replaces it.

## Cleaning up

The probe stops itself after seven days. To stop it sooner:

```bash
oc --kubeconfig outside.kubeconfig delete cronjob exterior-probe -n exterior-probe
```

To run the week again, delete `traffic-corpus-status` in `workload-traffic` so the probe picks a new start time.
