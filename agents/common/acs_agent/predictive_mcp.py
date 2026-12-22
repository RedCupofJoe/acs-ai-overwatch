"""HTTP MCP wrapper around the two trained models.

Tools: score_quorum. The investigator casts the ACS vote itself.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from acs_agent.campaign import score_models, train_models
from acs_agent.train_predictive import load_jsonl

app = FastAPI(title="Predictive MCP", version="0.1.0")
_ARTIFACT: dict[str, Any] | None = None


def artifact() -> dict[str, Any]:
    global _ARTIFACT
    path = os.getenv("PREDICTIVE_ARTIFACT", "").strip()
    if path and Path(path).is_file():
        try:
            loaded = json.loads(Path(path).read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, dict) and "svm" in loaded and "predictive" in loaded:
            return loaded
    if _ARTIFACT is None:
        fallback = os.getenv("PREDICTIVE_TRAIN_LOGS", "/opt/predictive/fixtures/train.jsonl")
        _ARTIFACT = train_models(load_jsonl(Path(fallback)))
    return _ARTIFACT


def _score(arguments: dict[str, Any]) -> dict[str, Any]:
    logs = arguments.get("logs")
    if not isinstance(logs, list):
        score_path = os.getenv("PREDICTIVE_SCORE_LOGS", "").strip()
        logs = load_jsonl(Path(score_path)) if score_path and Path(score_path).is_file() else []
    return score_models(
        artifact(),
        logs,
        str(arguments.get("alerting_node") or "rosey-regrets"),
        str(arguments.get("query") or ""),
    )


def rpc(body: dict[str, Any]) -> dict[str, Any]:
    method = str(body.get("method") or "")
    request_id = body.get("id")
    if method == "initialize":
        result = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "predictive-mcp", "version": "0.1.0"},
        }
    elif method == "tools/list":
        result = {
            "tools": [
                {
                    "name": "score_quorum",
                    "description": "Score every node with the short-window SVM and the long-window predictive model.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "alerting_node": {"type": "string"},
                            "query": {"type": "string"},
                            "logs": {"type": "array"},
                        },
                    },
                }
            ]
        }
    elif method == "tools/call":
        params = body.get("params") or {}
        name = params.get("name")
        if name != "score_quorum":
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "unknown tool"}}
        scored = _score(params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": json.dumps(scored)}], "structuredContent": scored}
    else:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "method not found"}}
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "role": "predictive-mcp"}


@app.post("/mcp")
def mcp(body: dict[str, Any]) -> dict[str, Any]:
    return rpc(body)


def run() -> None:
    import uvicorn

    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8080")))


if __name__ == "__main__":
    run()
