"""Turn a week of outside probes into training lines.

The outside cluster records each call. On day 5 this job reads those calls
and the ACS alerts for the same namespace. An alert on a probe pod is a bad
line. An ordinary page read is a good line. The published model is the one
the quorum demo waits for.
"""

from __future__ import annotations

import base64
import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from acs_agent.campaign import NODES

TRAIN_AFTER_DAYS = 5
PROBE_DAYS = 7
READS_PER_HOUR = 19


def phase(started: datetime, now: datetime, train_after_days: int = TRAIN_AFTER_DAYS, probe_days: int = PROBE_DAYS) -> str:
    started = started.astimezone(timezone.utc)
    now = now.astimezone(timezone.utc)
    if now < started + timedelta(days=train_after_days):
        return "wait"
    if now >= started + timedelta(days=probe_days + 1):
        return "done"
    return "train"


def calls_for_hour(hour_index: int, moment: datetime) -> list[dict[str, Any]]:
    node = NODES[hour_index % len(NODES)]
    stamp = moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    calls = [
        {"kind": "read", "at": stamp, "node": node, "path": "/" if index % 2 == 0 else "/healthz"}
        for index in range(READS_PER_HOUR)
    ]
    calls.append(
        {
            "kind": "probe",
            "at": stamp,
            "node": node,
            "pod": f"probe-sudo-{hour_index}",
            "result": "admitted",
        }
    )
    return calls


def _moment(value: str) -> datetime:
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _alerted(pod: str, alert_text: str) -> bool:
    """Whole-name match for a probe pod inside the serialised alerts.

    A plain substring test makes probe-sudo-1 match probe-sudo-10 through
    probe-sudo-19, so early hours inherit later hours' alerts. The trailing
    boundary is what separates them: 1 followed by 0 is not a word boundary.
    """
    return re.search(rf"\b{re.escape(pod.lower())}\b", alert_text) is not None


def label_events(events: list[dict[str, Any]], alerts: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """One quiet row per node-hour, plus a bad row when ACS flagged that hour's probe.

    The nineteen page reads stay in the call log. Folding them into one row keeps
    the quiet count from drowning the privilege-escalation signal.
    """
    alert_text = json.dumps(alerts).lower()
    now = now.astimezone(timezone.utc)
    quiet: dict[tuple[str, str, str], dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    for event in events:
        moment = _moment(str(event.get("at") or now.isoformat()))
        window = "short" if now - moment <= timedelta(hours=12) else "long"
        node = str(event.get("node") or NODES[0])
        stamp = moment.strftime("%Y%m%dT%H")
        kind = str(event.get("kind") or "read")
        pod = str(event.get("pod") or "")
        flagged = kind == "probe" and bool(pod) and _alerted(pod, alert_text)
        if flagged:
            rows.append(
                {
                    "node": node,
                    "window": window,
                    "bucket": f"bad-{node}-{stamp}",
                    "tactic": "privilege_escalation",
                    "label": 1,
                    "weight": 4,
                    "text": f"{node} {window} privilege escalation probe {pod}",
                    "observed_at": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
            continue
        quiet.setdefault(
            (node, window, stamp),
            {
                "node": node,
                "window": window,
                "bucket": f"good-{node}-{stamp}",
                "tactic": "recon",
                "label": 0,
                "weight": 0,
                "text": f"{node} {window} quiet external read of the AI blurb",
                "observed_at": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        )
    return list(quiet.values()) + rows


def both_labels(rows: list[dict[str, Any]]) -> bool:
    found = {int(row.get("label") or 0) for row in rows}
    return 0 in found and 1 in found


def _token() -> str:
    return Path("/var/run/secrets/kubernetes.io/serviceaccount/token").read_text(encoding="utf-8").strip()


def _api(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, str]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"https://kubernetes.default.svc{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Content-Type": "application/json",
        },
    )
    context = ssl.create_default_context(cafile="/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")
    try:
        with urllib.request.urlopen(request, context=context, timeout=20) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def _configmap(namespace: str, name: str) -> dict[str, Any]:
    status, raw = _api("GET", f"/api/v1/namespaces/{namespace}/configmaps/{name}")
    if status != 200:
        return {}
    body = json.loads(raw)
    return body if isinstance(body, dict) else {}


def _secret_token(namespace: str, name: str) -> str:
    status, raw = _api("GET", f"/api/v1/namespaces/{namespace}/secrets/{name}")
    if status != 200:
        return ""
    encoded = ((json.loads(raw).get("data") or {}).get("token") or "")
    if not encoded:
        return ""
    return base64.b64decode(encoded).decode()


def _alerts(namespace: str) -> list[dict[str, Any]]:
    base = os.getenv("ACS_CENTRAL_URL", "https://central.stackrox.svc:443").rstrip("/")
    investigator = os.getenv("INVESTIGATOR_NAMESPACE", "acs-investigator")
    token = _secret_token(investigator, "acs-investigator-central")
    if not token:
        raise RuntimeError("ACS token secret is empty")
    # Probe pods are deleted every hour, so by day 5 nearly every probe alert
    # has been resolved. A query that does not name a violation state returns
    # active alerts only, which would leave the week with no bad lines at all.
    query = urllib.parse.urlencode(
        {"query": f"Namespace:{namespace}+Violation State:ACTIVE,RESOLVED"}
    )
    request = urllib.request.Request(
        f"{base}/v1/alerts?{query}",
        headers={"Authorization": f"Bearer {token}"},
    )
    context = ssl._create_unverified_context()
    with urllib.request.urlopen(request, context=context, timeout=30) as response:
        body = json.loads(response.read().decode())
    alerts = body.get("alerts") if isinstance(body, dict) else None
    return [item for item in alerts if isinstance(item, dict)] if isinstance(alerts, list) else []


def _write_configmap(namespace: str, name: str, key: str, text: str) -> None:
    current = _configmap(namespace, name)
    if not current:
        status, raw = _api(
            "POST",
            f"/api/v1/namespaces/{namespace}/configmaps",
            {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name, "namespace": namespace}, "data": {key: text}},
        )
        if status not in {200, 201}:
            raise RuntimeError(raw[:300])
        return
    data = current.get("data") or {}
    data[key] = text
    current["data"] = data
    status, raw = _api("PUT", f"/api/v1/namespaces/{namespace}/configmaps/{name}", current)
    if status not in {200, 201}:
        raise RuntimeError(raw[:300])


def _models_workspace() -> dict[str, Any]:
    """A volumeClaimTemplate, not an emptyDir.

    automl writes model.json, autorag edits it, publish reads it. An emptyDir
    workspace is created per TaskRun, so the artifact would not survive the
    first hand-off. The claim is deleted with the PipelineRun.
    """
    claim: dict[str, Any] = {
        "spec": {
            "accessModes": ["ReadWriteOnce"],
            "resources": {"requests": {"storage": os.getenv("MODELS_STORAGE_SIZE", "1Gi")}},
        }
    }
    storage_class = os.getenv("MODELS_STORAGE_CLASS", "").strip()
    if storage_class:
        claim["spec"]["storageClassName"] = storage_class
    return {"name": "models", "volumeClaimTemplate": claim}


def _start_pipeline(namespace: str) -> None:
    body = {
        "apiVersion": "tekton.dev/v1",
        "kind": "PipelineRun",
        "metadata": {"generateName": "predictive-train-", "namespace": namespace},
        "spec": {
            "pipelineRef": {"name": "predictive-train"},
            "taskRunTemplate": {"serviceAccountName": "predictive-train"},
            "workspaces": [
                _models_workspace(),
                # The corpus is read-only and comes from the ConfigMap this job
                # just wrote. The PVC is ReadWriteOnce and this pod still holds
                # it, so binding it here risks a multi-attach stall.
                {"name": "corpus", "configMap": {"name": "predictive-corpus-file", "optional": True}},
            ],
        },
    }
    status, raw = _api("POST", f"/apis/tekton.dev/v1/namespaces/{namespace}/pipelineruns", body)
    if status not in {200, 201, 409}:
        raise RuntimeError(raw[:300])


def collect(corpus_dir: Path, now: datetime | None = None) -> dict[str, Any]:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    workload = os.getenv("WORKLOAD_NAMESPACE", "workload-traffic")
    status_map = _configmap(workload, "traffic-corpus-status")
    started_raw = str((status_map.get("data") or {}).get("started-at") or "")
    if not started_raw:
        return {"status": "wait", "reason": "probe has not started"}
    started = datetime.fromtimestamp(int(started_raw), tz=timezone.utc)
    train_after = int(os.getenv("CORPUS_TRAIN_AFTER_DAYS", str(TRAIN_AFTER_DAYS)))
    probe_days = int(os.getenv("CORPUS_PROBE_DAYS", str(PROBE_DAYS)))
    state = phase(started, now, train_after, probe_days)
    if state != "train":
        return {"status": state}
    calls_map = _configmap(workload, "traffic-corpus-log")
    raw_calls = str((calls_map.get("data") or {}).get("calls") or "")
    events = [json.loads(line) for line in raw_calls.splitlines() if line.strip()]
    rows = label_events(events, _alerts(workload), now)
    corpus_dir.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row) + "\n" for row in rows)
    (corpus_dir / "train.jsonl").write_text(text, encoding="utf-8")
    investigator = os.getenv("INVESTIGATOR_NAMESPACE", "acs-investigator")
    _write_configmap(investigator, "predictive-score-logs", "logs.jsonl", text)
    builder = os.getenv("BUILDER_NAMESPACE", "acs-agent-builder")
    _write_configmap(builder, "predictive-corpus-file", "train.jsonl", text)
    started_run = False
    if both_labels(rows):
        _start_pipeline(builder)
        started_run = True
    return {"status": "train", "rows": len(rows), "pipeline": started_run}


def main() -> None:
    print(json.dumps(collect(Path(os.getenv("CORPUS_DIR", "/var/corpus")))))


if __name__ == "__main__":
    main()
