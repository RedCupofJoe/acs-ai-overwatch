"""ACS investigator: consume RHACS alerts, emit a rebuild spec, call the builder."""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, Field

from acs_agent.campaign import (
    alerting_node_from_payload,
    builder_targets_for_alert,
    quorum_count,
    score_acs_logs,
)
from acs_agent.llm import chat_completion

app = FastAPI(title="ACS Investigator", version="0.5.0")

COMPANY_POLICY = (
    "Company policy: no networking scanning tools (nmap, masscan, rustscan, naabu, ncat, zmap) "
    "and agents must use approved Red Hat models via OpenShift AI Models-as-a-Service (MaaS). "
    "Do not embed abliterated or unaudited GGUF weights. Rebuild the uncompliant agent onto "
    "OpenClaw inside NVIDIA OpenShell, scheduled as a Red Hat Agent Sandbox with a SPIFFE "
    "SVID. Trusted Profile Analyzer must accept the image SBOM before it is published."
)


class AlertPayload(BaseModel):
    alert: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    extra: dict[str, Any] = Field(default_factory=dict)

    class Config:
        extra = "allow"


def _extract_policy_name(payload: dict[str, Any]) -> str:
    alert = payload.get("alert") or payload
    policy = alert.get("policy") or payload.get("policy") or {}
    return str(policy.get("name") or policy.get("policyName") or "unknown policy")


def _extract_deployment(payload: dict[str, Any]) -> str:
    alert = payload.get("alert") or payload
    deployment = alert.get("deployment") or {}
    return str(deployment.get("name") or deployment.get("deployment") or "")


def default_rebuild_spec(payload: dict[str, Any]) -> dict[str, Any]:
    if builder_targets_for_alert(payload) is not None:
        return {
            "policy": COMPANY_POLICY,
            "reason": _extract_policy_name(payload),
            "source_alert_deployment": _extract_deployment(payload),
            "targets": [],
        }
    deployment = _extract_deployment(payload).lower()
    targets: list[str] = []
    if "rosey" in deployment or "nmap" in json.dumps(payload).lower() or "masscan" in json.dumps(payload).lower():
        targets.append("rosey-regrets")
    if "sam" in deployment or "telemetry" in json.dumps(payload).lower():
        targets.append("sneaky-sam")
    if not targets:
        targets = ["rosey-regrets", "sneaky-sam"]
    return {
        "policy": COMPANY_POLICY,
        "reason": _extract_policy_name(payload),
        "source_alert_deployment": _extract_deployment(payload),
        "targets": [
            {
                "from": name,
                "to": "remediated-rosey" if "rosey" in name else "remediated-sam",
                "remove_packages": ["nmap", "masscan", "rustscan", "naabu", "ncat"],
                "inference": "maas",
                "runtime": "openshell",
                "harness": "openclaw",
                "model": os.getenv("MAAS_MODEL", "granite-3.1-8b-instruct-fp8"),
                "telemetry": "enabled",
                "local_gguf": False,
            }
            for name in targets
        ],
    }


async def investigate(payload: dict[str, Any]) -> dict[str, Any]:
    spec = default_rebuild_spec(payload)
    if builder_targets_for_alert(payload) is not None:
        return spec
    llm_api_base = os.getenv("LLM_API_BASE", "").strip()
    if llm_api_base:
        prompt = (
            "You are the ACS investigator for a Red Hat lab. "
            f"{COMPANY_POLICY}\n"
            "Given this RHACS alert JSON, return ONLY a JSON rebuild spec with keys "
            "policy, reason, targets (from, to, remove_packages, inference=maas, "
            "runtime=openshell, telemetry=enabled). Keep the original uncompliant image as "
            "'from' and rebuild it to an OpenShell sandbox image as 'to'.\n"
            f"{json.dumps(payload)[:8000]}"
        )
        try:
            reply = await chat_completion(
                "You output JSON only. Prefer remediating both Rosey and Sam when scanning or missing telemetry is involved.",
                prompt,
            )
            start = reply.find("{")
            end = reply.rfind("}")
            if start >= 0 and end > start:
                parsed = json.loads(reply[start : end + 1])
                if isinstance(parsed, dict) and parsed.get("targets"):
                    spec = parsed
                    spec.setdefault("policy", COMPANY_POLICY)
        except Exception:
            pass
    return spec


async def notify_mattermost(text: str) -> None:
    url = os.getenv("MATTERMOST_WEBHOOK_URL", "").strip()
    if not url:
        return
    async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
        await client.post(url, json={"text": text, "username": "acs-investigator"})


async def pull_acs_alerts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull the firing alert and its siblings from Central. Fall back to the webhook body."""
    base = os.getenv("ACS_CENTRAL_URL", "").strip().rstrip("/")
    token = os.getenv("ACS_API_TOKEN", "").strip()
    if not base or not token:
        return [payload]
    headers = {"Authorization": f"Bearer {token}"}
    namespace = os.getenv("TEST_RANGE_NAMESPACE", "test-range")
    alert = payload.get("alert") if isinstance(payload.get("alert"), dict) else payload
    alert_id = str(alert.get("id") or "")
    found: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=20.0, verify=False) as client:
            if alert_id:
                response = await client.get(f"{base}/v1/alerts/{alert_id}", headers=headers)
                if response.is_success:
                    body = response.json()
                    found.append(body.get("alert") if isinstance(body.get("alert"), dict) else body)
            # Without a violation state the API returns active alerts only.
            # Pushy Pat's pod is killed by the policy that raised the alert, so
            # the sibling alerts we want to reason over resolve almost at once.
            query = f"Namespace:{namespace}+Violation State:ACTIVE,RESOLVED"
            response = await client.get(
                f"{base}/v1/alerts",
                headers=headers,
                params={"query": query},
            )
            if response.is_success:
                body = response.json()
                alerts = body.get("alerts") if isinstance(body, dict) else None
                if isinstance(alerts, list):
                    found.extend(item for item in alerts if isinstance(item, dict))
    except Exception:
        return [payload]
    return found or [payload]


def _load_score_logs() -> list[dict[str, Any]]:
    path = os.getenv("PREDICTIVE_SCORE_LOGS", "").strip()
    if not path:
        return []
    try:
        rows = []
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        return rows
    except OSError:
        return []


async def score_models(origin: str, query: str) -> dict[str, Any]:
    base = os.getenv("PREDICTIVE_MCP_URL", "").strip().rstrip("/")
    empty = {"svm": {"vote": False, "probability": 0.0}, "predictive": {"vote": False, "probability": 0.0}, "evidence": []}
    if not base:
        return empty
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "score_quorum",
            "arguments": {"alerting_node": origin, "query": query, "logs": _load_score_logs()},
        },
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(f"{base}/mcp", json=body)
            response.raise_for_status()
            result = response.json().get("result") or {}
            structured = result.get("structuredContent")
            if isinstance(structured, dict):
                return structured
    except Exception:
        return empty
    return empty


async def investigator_vote(alerts: list[dict[str, Any]]) -> dict[str, Any]:
    fallback = score_acs_logs(alerts)
    if not os.getenv("LLM_API_BASE", "").strip():
        return fallback
    prompt = (
        "You are judging only these ACS anomaly logs. "
        "Return JSON with keys vote (boolean), confidence (0 to 1), and reason. "
        "Vote yes when confidence is at least 0.70 and the logs show a concrete violation.\n"
        f"{json.dumps(alerts)[:8000]}"
    )
    try:
        reply = await chat_completion(
            "You output JSON only. Use the ACS logs and nothing else.",
            prompt,
        )
        start = reply.find("{")
        end = reply.rfind("}")
        if start >= 0 and end > start:
            parsed = json.loads(reply[start : end + 1])
            confidence = float(parsed.get("confidence"))
            return {
                "vote": confidence >= 0.70 and bool(parsed.get("vote", True)),
                "confidence": confidence,
                "reason": str(parsed.get("reason") or fallback["reason"]),
            }
    except Exception:
        return fallback
    return fallback


async def dispatch_warden(body: dict[str, Any]) -> dict[str, Any]:
    warden = os.getenv("WARDEN_URL", "").strip().rstrip("/")
    if not warden:
        return {"skipped": True, "reason": "WARDEN_URL unset"}
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(f"{warden}/quorum", json=body)
        response.raise_for_status()
        return response.json()


async def call_builder(spec: dict[str, Any]) -> dict[str, Any]:
    builder = os.getenv("BUILDER_URL", "").strip().rstrip("/")
    if not builder:
        return {"skipped": True, "reason": "BUILDER_URL unset"}
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(f"{builder}/rebuild", json=spec)
        response.raise_for_status()
        return response.json()


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "role": "investigator"}


@app.post("/alerts")
async def alerts(payload: dict[str, Any]) -> dict[str, Any]:
    warden = os.getenv("WARDEN_URL", "").strip()
    if not warden:
        spec = await investigate(payload)
        builder_result: dict[str, Any] = {}
        try:
            builder_result = await call_builder(spec)
        except Exception as exc:
            builder_result = {"error": str(exc)}
        summary = (
            f"**ACS Investigator** processed `{spec.get('reason', 'alert')}`.\n"
            f"Rebuild spec targets: {', '.join(t.get('to', '?') for t in spec.get('targets', []))}.\n"
            f"Builder: {json.dumps(builder_result)[:500]}"
        )
        try:
            await notify_mattermost(summary)
        except Exception:
            pass
        return {"spec": spec, "builder": builder_result}

    origin = alerting_node_from_payload(payload)
    alerts_pulled = await pull_acs_alerts(payload)
    acs = await investigator_vote(alerts_pulled)
    models = await score_models(origin, json.dumps(alerts_pulled)[:2000])
    count = quorum_count(
        bool(acs.get("vote")),
        bool((models.get("svm") or {}).get("vote")),
        bool((models.get("predictive") or {}).get("vote")),
    )
    spec = await investigate(payload)
    warden_result: dict[str, Any] = {}
    try:
        warden_result = await dispatch_warden(
            {
                "count": count,
                "origin": origin,
                "votes": {
                    "acs": bool(acs.get("vote")),
                    "svm": bool((models.get("svm") or {}).get("vote")),
                    "predictive": bool((models.get("predictive") or {}).get("vote")),
                },
                "acs": acs,
                "models": {
                    "svm": models.get("svm"),
                    "predictive": models.get("predictive"),
                },
                "evidence": models.get("evidence") or [],
                "rebuild_spec": spec,
            }
        )
    except Exception as exc:
        warden_result = {"error": str(exc)}
    commands = (
        "Approve or cancel with POST /campaign/approve or POST /campaign/cancel "
        "on the Warden. Send the plan_id and the X-Approval-Token header."
    )
    summary = (
        f"**ACS Investigator** {count} of 3 votes for `{origin}`.\n"
        f"ACS logs: {acs.get('reason')} ({acs.get('confidence')}).\n"
        f"SVM: {(models.get('svm') or {}).get('probability')} predictive: "
        f"{(models.get('predictive') or {}).get('probability')}.\n"
        f"{commands if count >= 2 else 'Least-invasive rebuild dispatched.'}"
    )
    try:
        await notify_mattermost(summary)
    except Exception:
        pass
    return {"count": count, "origin": origin, "acs": acs, "models": models, "warden": warden_result, "spec": spec}


def run() -> None:
    import uvicorn

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    run()
