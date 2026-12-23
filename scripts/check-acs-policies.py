#!/usr/bin/env python3
"""Check rendered RHACS SecurityPolicy objects against ACS's own stage rules.

ACS refuses a policy whose criteria or enforcement actions do not belong to the
lifecycle stages it declares. The SecurityPolicy CR still applies cleanly when
that happens, so Argo CD stays green while the policy never reaches Central.
That silent failure has cost this repo three working policies, so it is checked
here instead of on the cluster.

    make check-policies

Rules, from the RHACS policy documentation:

* Process criteria are runtime-only. A policy carrying one cannot declare BUILD
  or DEPLOY.
* Enforcement actions belong to a single stage: FAIL_BUILD to BUILD;
  SCALE_TO_ZERO, FAIL_DEPLOYMENT_CREATE and FAIL_DEPLOYMENT_UPDATE to DEPLOY;
  KILL_POD and FAIL_KUBE_REQUEST to RUNTIME.
* eventSource only applies to a runtime policy; everything else is
  NOT_APPLICABLE.
"""

from __future__ import annotations

import re
import subprocess
import sys

RUNTIME_FIELDS = {
    "Process Name",
    "Process Ancestor",
    "Process Args",
    "Process UID",
    "Unexpected Process Executed",
}
STAGE_FOR_ENFORCEMENT = {
    "FAIL_BUILD_ENFORCEMENT": "BUILD",
    "SCALE_TO_ZERO_ENFORCEMENT": "DEPLOY",
    "UNSATISFIABLE_NODE_CONSTRAINT_ENFORCEMENT": "DEPLOY",
    "FAIL_DEPLOYMENT_CREATE_ENFORCEMENT": "DEPLOY",
    "FAIL_DEPLOYMENT_UPDATE_ENFORCEMENT": "DEPLOY",
    "KILL_POD_ENFORCEMENT": "RUNTIME",
    "FAIL_KUBE_REQUEST_ENFORCEMENT": "RUNTIME",
}

RENDERS: tuple[tuple[str, list[str]], ...] = (
    ("misbehavior, monitor mode", ["gitops/helm/acs-ai-overwatch-misbehavior"]),
    (
        "misbehavior, enforce mode",
        ["gitops/helm/acs-ai-overwatch-misbehavior", "--set", "enforcement.mode=enforce"],
    ),
    (
        "misbehavior, Path D external release",
        [
            "gitops/helm/acs-ai-overwatch-misbehavior",
            "-f",
            "gitops/helm/acs-ai-overwatch-misbehavior/values-external.yaml",
        ],
    ),
    # waitForCrds gates these templates on a CRD lookup that cannot succeed
    # without a cluster. Turning it off is what makes the policies render here.
    (
        "approved",
        ["gitops/helm/acs-ai-overwatch-approved", "--set", "platformResources.waitForCrds=false"],
    ),
    (
        "platform",
        [
            "gitops/helm/acs-ai-overwatch",
            "-f",
            "gitops/helm/acs-ai-overwatch/values.yaml",
            "-f",
            "gitops/helm/acs-ai-overwatch/values-poc.yaml",
            "--set",
            "cluster.appsDomain=apps.example.com",
            "--set",
            "clusterDiscovery.enabled=false",
            "--set",
            "platformResources.waitForCrds=false",
        ],
    ),
)


def problems(doc: str) -> list[str]:
    stages = set(re.findall(r"^\s+- (BUILD|DEPLOY|RUNTIME)$", doc, re.M))
    fields = {value.strip() for value in re.findall(r"fieldName:\s*(.+)", doc)}
    actions = set(re.findall(r"^\s+- (\w+_ENFORCEMENT)$", doc, re.M))
    source = re.search(r"eventSource:\s*(\S+)", doc)
    source = source.group(1) if source else "NOT_APPLICABLE"

    found: list[str] = []
    runtime_fields = fields & RUNTIME_FIELDS
    if runtime_fields and stages - {"RUNTIME"}:
        found.append(
            f"runtime-only {sorted(runtime_fields)} with stages {sorted(stages)}; "
            "ACS rejects a build or deploy policy that carries a runtime criterion"
        )
    for action in sorted(actions):
        needed = STAGE_FOR_ENFORCEMENT.get(action)
        if needed and needed not in stages:
            found.append(f"{action} needs the {needed} stage, policy has {sorted(stages)}")
    if source != "NOT_APPLICABLE" and "RUNTIME" not in stages:
        found.append(f"eventSource {source} is only valid on a runtime policy")
    if source == "NOT_APPLICABLE" and runtime_fields:
        found.append(f"{sorted(runtime_fields)} needs eventSource DEPLOYMENT_EVENT")
    if not stages:
        found.append("no lifecycleStages")
    return found


def check_release_collisions(names_by_render: dict[str, set[str]]) -> int:
    """Two releases of the misbehavior chart must not claim the same policy.

    A policyName is global in ACS Central. If the default release and the
    Path D release both declare one, they are the same object and whichever
    Argo CD Application syncs last silently overwrites the other.
    """
    default = names_by_render.get("misbehavior, monitor mode", set())
    external = names_by_render.get("misbehavior, Path D external release", set())
    if not default or not external:
        return 0
    shared = sorted(default & external)
    print("\ndefault release vs Path D release")
    if shared:
        for name in shared:
            print(f"  FAIL  {name} is declared by both releases")
        print("        add an override to values-external.yaml")
        return len(shared)
    print(f"  ok    {len(default)} and {len(external)} policies, no shared names")
    return 0


def main() -> int:
    failures = 0
    names_by_render: dict[str, set[str]] = {}
    for label, args in RENDERS:
        rendered = subprocess.run(
            ["helm", "template", "check", *args], capture_output=True, text=True
        )
        if rendered.returncode:
            print(f"FAIL  {label}: helm template failed\n{rendered.stderr.strip()[:400]}")
            failures += 1
            continue
        docs = [d for d in rendered.stdout.split("\n---\n") if "kind: SecurityPolicy" in d]
        print(f"\n{label} ({len(docs)} policies)")
        names_by_render[label] = set()
        for doc in docs:
            name = re.search(r"policyName:\s*(\S+)", doc)
            name = name.group(1) if name else "<unnamed>"
            names_by_render[label].add(name)
            found = problems(doc)
            print(f"  {'FAIL' if found else 'ok  '}  {name}")
            for problem in found:
                print(f"          {problem}")
            failures += len(found)

    failures += check_release_collisions(names_by_render)

    print()
    if failures:
        print(f"{failures} problem(s). These policies would not reach ACS Central.")
        return 1
    print("All policies are consistent with their lifecycle stages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
