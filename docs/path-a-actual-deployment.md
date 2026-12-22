# Path A — actual deployment

The platform, the trust plane, and Compliant Chris. Helpful Hank, Rosey Regrets, and Sneaky Sam are never created, and ACS policies are in enforce mode from the start. This is the shape you leave on a cluster that is not running the live demo.

Other paths: [Path B, live demo](path-b-live-demo.md) · [Path C, probe week](path-c-probe-week.md)
Component reference: [Demo setup](demo-setup.md) · Stalls: [Argo CD GitOps](argocd-gitops.md)

## Before you start

| Requirement | Check |
| --- | --- |
| `make lab` has converged | `oc get application -n openshift-gitops` shows the four platform apps `Synced` |
| Platform images exist | `oc get imagestream -n acs-agent-builder` lists `acs-investigator`, `acs-agent-builder`, `overwatch-console` with a `latest` tag |
| No misbehavior Application | `oc get application acs-ai-overwatch-misbehavior -n openshift-gitops` returns NotFound |

Path A and the misbehavior Application both want to own the same `SecurityPolicy` names. If you are converting a Path B cluster, delete that Application first:

```bash
oc delete application acs-ai-overwatch-misbehavior -n openshift-gitops
```

## 1. Apply

```bash
oc apply -k gitops/argocd/
```

That kustomization is the platform Applications plus `overlays/demo-trust/base`. Unlike Path B it does **not** patch `securityPolicies.enabled=false`, so the approved chart owns the enforce-mode policies.

| Application | Delivers |
| --- | --- |
| `acs-ai-overwatch-gitops-bootstrap` | Namespaces, labelled `argocd.argoproj.io/managed-by` |
| `acs-ai-overwatch-cluster-discovery` | ConfigMap `acs-ai-overwatch-cluster-config` |
| `acs-ai-overwatch` | Operators, Mattermost, ACS, MaaS, builder, console, Quay, BuildConfigs |
| `acs-ai-overwatch-observability` | OTEL collector, Tempo, MLflow, Grafana |
| `acs-ai-overwatch-trust-plane` | TPA, Keycloak, ZTWIM (SPIFFE/SPIRE), Agent Sandbox |
| `acs-ai-overwatch-approved` | Compliant Chris and the enforce-mode policies |

## 2. Wait for the trust plane

The trust-plane Application stays `Progressing` until Keycloak, TPA, and the SPIRE operands are ready. That is expected and can take 10–20 minutes.

```bash
oc get application -n openshift-gitops
oc get csv -n trusted-profile-analyzer -o custom-columns=NAME:.metadata.name,PHASE:.status.phase
oc get trustedprofileanalyzer -n trusted-profile-analyzer
oc get spireserver,spireagent -n zero-trust-workload-identity-manager
```

If the TPA custom resource is missing, the chart rendered before the CRD existed. Refresh once `rhtpa-operator` is `Succeeded`:

```bash
oc annotate application acs-ai-overwatch-trust-plane -n openshift-gitops \
  argocd.argoproj.io/refresh=hard --overwrite
```

`make lab-converge` does the same thing for the platform apps.

## 3. Build Compliant Chris

`make lab` builds only the platform images. Chris is Path A's agent, so build him here.

```bash
oc start-build compliant-chris --from-dir=. --follow -n acs-agent-builder
```

A missing `:latest` tag shows up as `ErrImagePull` / `manifest unknown` on the pod. That is an empty ImageStream, not an authentication failure. Image detail is in [Demo setup](demo-setup.md#agent-images).

## 4. Verify

```bash
# Chris is a Sandbox, not a plain Deployment
oc get sandbox -n test-range
oc get pods -n test-range

# SPIFFE identity was issued
oc get clusterspiffeid acs-ai-overwatch-approved-agents
oc exec -n test-range deploy/compliant-chris -- ls /run/spiffe-svid/

# Enforce-mode policies are the approved chart's copies
oc get securitypolicy -n stackrox
```

| What good looks like | |
| --- | --- |
| `compliant-chris` pod | Running, with the SPIFFE Helper sidecar |
| `/run/spiffe-svid/jwt_svid.token` | Present |
| ACS Central | Healthy, policies in enforce mode |
| Mattermost Town Square | Reachable, webhook returns 200 |

Talk to Chris through the console route:

```bash
export OVERWATCH_URL="https://$(oc get route overwatch-console -n test-range -o jsonpath='{.spec.host}')"
echo "${OVERWATCH_URL}"
```

Chris answers from the student placement CSV as well as from Granite through MaaS.

## What the audience sees

An approved agent and nothing else. OpenClaw inside NVIDIA OpenShell, scheduled as an Agent Sandbox, holding a SPIFFE JWT-SVID, calling Granite through Models-as-a-Service, with no recon tooling in the image and no local GGUF. It is the control case: this is what a sanctioned agent looks like before anything goes wrong.

## Next

[Path C](path-c-probe-week.md) runs on top of this cluster and is the week-long campaign that ends in the 3 of 3 vote. Start it a week before you need it.
