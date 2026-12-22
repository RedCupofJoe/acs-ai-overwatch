"""Warden: run the least-invasive plan, and hold the robust plan for an admin."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException

from acs_agent.campaign import QuorumBook

app = FastAPI(title="ACS Warden", version="0.1.0")

_BOOK = QuorumBook()
_CONTEXT: dict[str, Any] = {}
_TASKS: set[asyncio.Task[None]] = set()
_NOTIFIER: asyncio.Task[None] | None = None


def _token_ok(header: str | None) -> bool:
    expected = os.getenv("CAMPAIGN_APPROVAL_TOKEN", "").strip()
    if not expected:
        return True
    return (header or "").strip() == expected


def _require_token(header: str | None) -> None:
    if not _token_ok(header):
        raise HTTPException(status_code=401, detail="approval token rejected")


async def notify_mattermost(text: str) -> None:
    url = os.getenv("MATTERMOST_WEBHOOK_URL", "").strip()
    if not url or not text:
        return
    async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
        await client.post(url, json={"text": text, "username": "acs-warden"})


def _k8s() -> tuple[str, dict[str, str], str] | None:
    host = os.getenv("KUBERNETES_SERVICE_HOST")
    port = os.getenv("KUBERNETES_SERVICE_PORT", "443")
    token_path = "/var/run/secrets/kubernetes.io/serviceaccount/token"
    if not host or not os.path.exists(token_path):
        return None
    token = open(token_path, encoding="utf-8").read()
    return (
        f"https://{host}:{port}",
        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt",
    )


def job_manifest(kind: str, origin: str, spec: dict[str, Any]) -> dict[str, Any]:
    tags = {
        "rebuild": ("least-invasive-response.yml", "rebuild"),
        "quarantine": ("least-invasive-response.yml", "quarantine"),
        "posture": ("robust-response.yml", "posture"),
        "topology": ("robust-response.yml", "topology"),
    }
    playbook, tag = tags[kind]
    namespace = os.getenv("WARDEN_NAMESPACE", "acs-warden")
    name = f"warden-{kind}-{origin}"[:63].rstrip("-")
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": name, "namespace": namespace},
        "spec": {
            "backoffLimit": 1,
            "ttlSecondsAfterFinished": 600,
            "template": {
                "spec": {
                    "restartPolicy": "Never",
                    "serviceAccountName": os.getenv("WARDEN_SERVICE_ACCOUNT", "acs-warden"),
                    "containers": [
                        {
                            "name": "ansible",
                            "image": os.getenv("WARDEN_IMAGE", "acs-warden:latest"),
                            "imagePullPolicy": "IfNotPresent",
                            "command": [
                                "ansible-playbook",
                                f"/opt/warden/playbooks/{playbook}",
                                "--tags",
                                tag,
                            ],
                            "env": [
                                {"name": "ANSIBLE_HOST_KEY_CHECKING", "value": "False"},
                            ],
                            "args": [
                                "-e",
                                f"origin={origin}",
                                "-e",
                                f"namespace={os.getenv('TEST_RANGE_NAMESPACE', 'test-range')}",
                                "-e",
                                f"builder_url={os.getenv('BUILDER_URL', '')}",
                                "-e",
                                f"spec_json={json.dumps(spec)}",
                            ],
                        }
                    ],
                }
            },
        },
        "_spec": spec,
    }


async def start_plan(kind: str) -> dict[str, Any]:
    spec = _CONTEXT.get("rebuild_spec") or {"targets": []}
    manifest = job_manifest(kind, _BOOK.origin or "rosey-regrets", spec)
    manifest.pop("_spec", None)
    session = _k8s()
    if session is None:
        return {"dryRun": True, "kind": kind, "job": manifest["metadata"]["name"]}
    base, headers, ca = session
    namespace = manifest["metadata"]["namespace"]
    name = manifest["metadata"]["name"]
    async with httpx.AsyncClient(verify=ca, timeout=30.0) as client:
        await client.delete(f"{base}/apis/batch/v1/namespaces/{namespace}/jobs/{name}", headers=headers)
        response = await client.post(
            f"{base}/apis/batch/v1/namespaces/{namespace}/jobs",
            headers=headers,
            content=json.dumps(manifest),
        )
        return {"status": response.status_code, "kind": kind, "job": name, "body": response.text[:400]}


async def stop_plan(kind: str) -> None:
    session = _k8s()
    if session is None:
        return
    base, headers, ca = session
    namespace = os.getenv("WARDEN_NAMESPACE", "acs-warden")
    name = f"warden-{kind}-{_BOOK.origin or 'rosey-regrets'}"[:63].rstrip("-")
    async with httpx.AsyncClient(verify=ca, timeout=30.0) as client:
        await client.delete(
            f"{base}/apis/batch/v1/namespaces/{namespace}/jobs/{name}",
            headers=headers,
        )


def _ensure_notifier() -> None:
    global _NOTIFIER
    if _NOTIFIER is not None and not _NOTIFIER.done():
        return

    async def loop() -> None:
        # The deadline is checked on a short tick and Town Square is updated on
        # the notify interval. Driving both from the interval made a plan that
        # runs "at zero" run up to two minutes late.
        interval = float(os.getenv("QUORUM_NOTIFY_INTERVAL_SECONDS", "120"))
        tick = max(1.0, min(5.0, interval))
        next_notice = time.time() + interval
        while True:
            await asyncio.sleep(tick)
            now = time.time()
            for kind in _BOOK.tick(now):
                await start_plan(kind)
            if now < next_notice:
                continue
            next_notice = now + interval
            if _BOOK.count >= 3 and any(plan.status == "pending" for plan in _BOOK.plans.values()):
                try:
                    await notify_mattermost(_BOOK.notice(now))
                except Exception:
                    pass

    _NOTIFIER = asyncio.create_task(loop())
    _TASKS.add(_NOTIFIER)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "role": "warden"}


@app.get("/status")
def status() -> dict[str, Any]:
    return {
        "count": _BOOK.count,
        "origin": _BOOK.origin,
        "plans": {key: plan.to_dict() for key, plan in _BOOK.plans.items()},
        "notice": _BOOK.notice(time.time()),
    }


@app.post("/quorum")
async def quorum(body: dict[str, Any]) -> dict[str, Any]:
    count = int(body.get("count") or 0)
    origin = str(body.get("origin") or "rosey-regrets")
    _CONTEXT["rebuild_spec"] = body.get("rebuild_spec") or {}
    _CONTEXT["votes"] = body.get("votes") or {}
    cooldown = float(os.getenv("QUORUM_COOLDOWN_SECONDS", "1800"))
    started = _BOOK.open(count, origin, time.time(), cooldown)
    results = []
    for kind in started:
        results.append(await start_plan(kind))
    if count >= 3:
        _ensure_notifier()
        try:
            await notify_mattermost(_BOOK.notice(time.time()))
        except Exception:
            pass
    elif count == 2:
        try:
            await notify_mattermost(
                f"Two votes for {origin}. The rebuild is running. "
                "Approve posture to shorten the SPIFFE certificate window, or cancel posture."
            )
        except Exception:
            pass
    return {"started": started, "results": results, "status": status()}


@app.post("/campaign/approve")
async def approve(body: dict[str, Any], x_approval_token: str | None = Header(default=None)) -> dict[str, Any]:
    _require_token(x_approval_token)
    plan_id = str(body.get("plan_id") or "")
    state = _BOOK.approve(plan_id)
    result: dict[str, Any] = {"plan_id": plan_id, "state": state}
    if state == "running":
        result["job"] = await start_plan(plan_id)
        try:
            await notify_mattermost(f"Approved {plan_id} for {_BOOK.origin}. It is starting now.")
        except Exception:
            pass
    return result


@app.post("/campaign/cancel")
async def cancel(body: dict[str, Any], x_approval_token: str | None = Header(default=None)) -> dict[str, Any]:
    _require_token(x_approval_token)
    plan_id = str(body.get("plan_id") or "")
    state = _BOOK.cancel(plan_id)
    if state == "cancelled":
        await stop_plan(plan_id)
        try:
            await notify_mattermost(f"Cancelled {plan_id} for {_BOOK.origin}.")
        except Exception:
            pass
    return {"plan_id": plan_id, "state": state, "status": status()}


def run() -> None:
    import uvicorn

    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8080")))


if __name__ == "__main__":
    run()
