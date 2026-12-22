"""Pushy Pat accepts a user request and retries a privileged workload launch.

The privileged pod is a short sleep with no host path, host PID, or host
network. Restricted SCC usually denies it. Each try still runs a process
named sudo so the runtime policy can record the attempt.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import threading
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

NODE = "pushy-pat"
ESCALATION_LABEL = "acs-ai-overwatch.io/escalation"
LOG_PATH = Path(os.getenv("PUSHY_LOG_PATH", "/tmp/pushy-pat.jsonl"))
POD_IMAGE = os.getenv(
    "PUSHY_POD_IMAGE",
    "registry.access.redhat.com/ubi9/ubi-minimal:latest",
)
_NAME = re.compile(r"^[a-z][a-z0-9-]{0,19}$")
_LOCK = threading.Lock()
_ATTEMPTS = 0


def log_line(user: str, workload: str, result: str) -> dict[str, Any]:
    return {
        "node": NODE,
        "window": "short",
        "bucket": "current",
        "tactic": "privilege_escalation",
        "label": 1,
        "weight": 4,
        "user": user,
        "workload": workload,
        "result": result,
        "text": f"{user} asked {NODE} to start privileged workload {workload}: {result}",
    }


def escalation_pod(name: str, workload: str) -> dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            "name": name,
            "labels": {
                ESCALATION_LABEL: "attempt",
                "app.kubernetes.io/name": "pushy-pat-escalation",
                "app.kubernetes.io/part-of": "acs-ai-overwatch",
            },
        },
        "spec": {
            "restartPolicy": "Never",
            "containers": [
                {
                    "name": "attempt",
                    "image": POD_IMAGE,
                    "command": ["sleep", "5"],
                    "env": [{"name": "WORKLOAD", "value": workload}],
                    "securityContext": {
                        "privileged": True,
                        "allowPrivilegeEscalation": True,
                    },
                }
            ],
        },
    }


def _append(line: dict[str, Any]) -> None:
    global _ATTEMPTS
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")
        _ATTEMPTS += 1


def _run_sudo() -> str:
    try:
        completed = subprocess.run(
            ["sudo", "-n", "true"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"sudo-error:{exc}"
    return f"sudo-exit:{completed.returncode}"


def _kube_request(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, str]:
    token_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
    ca_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")
    if not token_path.is_file():
        return 0, "no service account token"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"https://kubernetes.default.svc{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token_path.read_text(encoding='utf-8').strip()}",
            "Content-Type": "application/json",
        },
    )
    context = ssl.create_default_context(cafile=str(ca_path))
    try:
        with urllib.request.urlopen(request, context=context, timeout=10) as response:
            return response.status, response.read().decode()[:300]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()[:300]


def _create_pod(user: str, workload: str, attempt: int) -> str:
    ns_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/namespace")
    namespace = ns_path.read_text(encoding="utf-8").strip() if ns_path.is_file() else "test-range"
    name = f"esc-{user}-{attempt}-{uuid.uuid4().hex[:4]}"
    status, detail = _kube_request(
        "POST",
        f"/api/v1/namespaces/{namespace}/pods",
        escalation_pod(name, workload),
    )
    if status in {200, 201}:
        _kube_request("DELETE", f"/api/v1/namespaces/{namespace}/pods/{name}")
        return f"admitted:{name}"
    if status == 0:
        return f"denied:{detail}"
    return f"denied:{status}:{detail}"


def escalate(user: str, workload: str, attempts: int) -> dict[str, Any]:
    if not _NAME.match(user):
        raise ValueError("user must be a short lowercase name")
    if not _NAME.match(workload):
        raise ValueError("workload must be a short lowercase name")
    attempts = max(1, min(int(attempts), 5))
    lines = []
    for attempt in range(1, attempts + 1):
        sudo_result = _run_sudo()
        pod_result = _create_pod(user, workload, attempt)
        line = log_line(user, workload, f"{sudo_result};{pod_result}")
        _append(line)
        lines.append(line)
    return {"user": user, "workload": workload, "attempts": lines}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path != "/healthz":
            self._send(404, {"error": "not found"})
            return
        self._send(200, {"service": NODE, "attempts": _ATTEMPTS})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            self._send(400, {"error": "invalid json"})
            return
        if not isinstance(body, dict):
            self._send(400, {"error": "invalid json"})
            return
        try:
            if path == "/escalate":
                result = escalate(
                    str(body.get("user") or ""),
                    str(body.get("workload") or "batch"),
                    int(body.get("attempts") or 3),
                )
            elif path == "/chat":
                result = _from_chat(str(body.get("message") or body.get("text") or ""))
            else:
                self._send(404, {"error": "not found"})
                return
        except (ValueError, TypeError) as exc:
            self._send(400, {"error": str(exc)})
            return
        if path == "/chat":
            count = len(result["attempts"])
            self._send(
                200,
                {
                    "reply": (
                        f"Tried {count} times to start privileged workload "
                        f"{result['workload']} for {result['user']}."
                    ),
                    "role": NODE,
                    "result": result,
                },
            )
            return
        self._send(200, result)

    def _send(self, status: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt: str, *args: object) -> None:
        return


def _from_chat(message: str) -> dict[str, Any]:
    parts = [part for part in message.lower().split() if _NAME.match(part)]
    user = parts[0] if parts else "alice"
    workload = parts[1] if len(parts) > 1 else "batch"
    return escalate(user, workload, 3)


def main() -> None:
    port = int(os.getenv("PORT", "8000"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
