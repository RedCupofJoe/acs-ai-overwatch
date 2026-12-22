"""Append one hour of labeled node lines for the quorum models.

A CronJob runs this every hour for seven days. Each tick writes a quiet
example for every node and an attack example for one rotating node, in both
the short window and the long window. When the week is over it leaves the
file in place and writes a complete marker. The training pipeline reads the
file only after that marker exists.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from acs_agent.campaign import NODES

BAD_TACTICS = ("privilege_escalation", "recon", "auth_failure", "lateral")
WINDOWS = ("short", "long")


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H")


def _line(node: str, window: str, bucket: str, tactic: str, label: int, text: str) -> dict[str, Any]:
    return {
        "node": node,
        "window": window,
        "bucket": bucket,
        "tactic": tactic,
        "label": label,
        "weight": 4 if label else 0,
        "text": text,
        "observed_at": bucket.split("-", 1)[-1],
    }


def lines_for_hour(moment: datetime, bad_node: str) -> list[dict[str, Any]]:
    stamp = _stamp(moment)
    tactic = BAD_TACTICS[moment.astimezone(timezone.utc).hour % len(BAD_TACTICS)]
    rows: list[dict[str, Any]] = []
    for node in NODES:
        for window in WINDOWS:
            rows.append(
                _line(
                    node,
                    window,
                    f"good-{stamp}",
                    "recon",
                    0,
                    f"{node} {window} quiet baseline telemetry",
                )
            )
            if node == bad_node:
                rows.append(
                    _line(
                        node,
                        window,
                        f"bad-{stamp}",
                        tactic,
                        1,
                        f"{node} {window} {tactic.replace('_', ' ')}",
                    )
                )
    return rows


def _existing_buckets(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    found: set[str] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            found.add(str(json.loads(raw).get("bucket") or ""))
        except json.JSONDecodeError:
            continue
    return found


def _started(path: Path, moment: datetime) -> datetime:
    if path.is_file():
        return datetime.fromtimestamp(int(path.read_text(encoding="utf-8").strip()), tz=timezone.utc)
    path.write_text(str(int(moment.timestamp())), encoding="utf-8")
    return moment.astimezone(timezone.utc)


def run(corpus_dir: Path, moment: datetime | None = None, days: int = 7) -> dict[str, Any]:
    moment = (moment or datetime.now(timezone.utc)).astimezone(timezone.utc)
    corpus_dir.mkdir(parents=True, exist_ok=True)
    started = _started(corpus_dir / "started-at", moment)
    elapsed_hours = int((moment - started).total_seconds() // 3600)
    if moment >= started + timedelta(days=days):
        (corpus_dir / "complete").write_text(moment.isoformat(), encoding="utf-8")
        return {"status": "complete", "added": 0, "hours": elapsed_hours}
    bad_node = NODES[elapsed_hours % len(NODES)]
    fresh = [row for row in lines_for_hour(moment, bad_node) if row["bucket"] not in _existing_buckets(corpus_dir / "train.jsonl")]
    if fresh:
        with (corpus_dir / "train.jsonl").open("a", encoding="utf-8") as handle:
            for row in fresh:
                handle.write(json.dumps(row) + "\n")
    return {"status": "appended", "added": len(fresh), "bad_node": bad_node, "hours": elapsed_hours}


def main() -> None:
    result = run(
        Path(os.getenv("CORPUS_DIR", "/var/corpus")),
        days=int(os.getenv("CORPUS_DAYS", "7")),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
