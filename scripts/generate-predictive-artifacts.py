#!/usr/bin/env python3
"""Generate the reference model and the quorum score-window fixtures.

    python3 scripts/generate-predictive-artifacts.py

Everything here is produced by the same functions day-5 collection uses --
`collect_probes.calls_for_hour` and `collect_probes.label_events` -- so the
committed artifacts live in the same feature space as a real capture.

That mattered: the hand-written fixtures this replaces emitted `recon`,
`lateral` and `auth_failure`, while the real collector only ever emits
`recon` and `privilege_escalation`. A model trained on a real week scored
those fixtures at p=0.027 and voted no, so `quorum.sh lockdown` -- documented
as the three-vote path -- returned 2 of 3 once day-5 training had run.

Re-run this whenever `TACTICS` or the collector's row shape changes, and
commit the result.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agents" / "common"))

from acs_agent.campaign import NODES, score_models, train_models  # noqa: E402
from acs_agent.collect_probes import calls_for_hour, label_events  # noqa: E402

FIXTURES = ROOT / "agents" / "predictive" / "fixtures"
MODELS = ROOT / "agents" / "predictive" / "models"

# Fixed instant so regenerating produces a stable diff.
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def week(hours: int, alerted_hours: set[int] | None = None) -> list[dict]:
    """Rows for `hours` of probe traffic, as the day-5 collector would label them.

    `alerted_hours` is the set of hour indices ACS raised an alert on. Leaving
    an hour out makes it a quiet hour, which is how the label-0 baseline and
    the label-1 escalations end up in one corpus.
    """
    if alerted_hours is None:
        alerted_hours = set(range(hours))
    events: list[dict] = []
    alerts: list[dict] = []
    for hour in range(hours):
        batch = calls_for_hour(hour, NOW - timedelta(hours=hour))
        events.extend(batch)
        if hour in alerted_hours:
            alerts.append({"deployment": {"name": batch[-1]["pod"]}, "process": "sudo"})
    return label_events(events, alerts, NOW)


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    print(f"  {path.relative_to(ROOT)}  {len(rows)} rows")


def votes_for(artifact: dict, rows: list[dict], origin: str) -> tuple[bool, bool]:
    scored = score_models(artifact, rows, origin, "sudo privilege escalation")
    return bool(scored["svm"]["vote"]), bool(scored["predictive"]["vote"])


def main() -> int:
    print("reference model")
    # A full seven days, every probe hour alerted: the shape a completed
    # Path C capture produces.
    artifact = train_models(week(hours=24 * 7))
    artifact["source"] = "acs-week-reference"
    artifact["generated_by"] = "scripts/generate-predictive-artifacts.py"
    artifact["note"] = (
        "Reference model for Path D. Generated from the same collector "
        "functions a real capture uses, not captured from a live cluster."
    )
    MODELS.mkdir(parents=True, exist_ok=True)
    out = MODELS / "reference-week.json"
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    weights = [round(w, 3) for w in artifact["predictive"]["weights"]]
    print(f"  {out.relative_to(ROOT)}")
    print(f"  predictive weights {weights}")

    print("\nscore-window fixtures")
    # Each fixture is a window the investigator scores. The vote count comes
    # from how much escalation evidence the peers carry, so the knob is how
    # many of the recent hours alerted.
    # The window boundary is 12 hours, and the probe rotates through the six
    # nodes one hour at a time. So a 12-hour corpus lands entirely in the short
    # window and gives every node exactly two hours -- enough for the SVM to see
    # hot peers while the long window stays empty and the predictive model
    # abstains. Going out to 48 hours puts evidence in both windows.
    plans = {
        "current-isolated.jsonl": (12, set()),            # quiet -> neither model fires
        "current-short.jsonl": (12, set(range(12))),      # short window only
        "current-both.jsonl": (48, set(range(48))),       # both windows
        "train.jsonl": (24 * 7, set(range(24 * 7))),      # a full week, for the offline trainer
    }
    built = {}
    for name, (hours, alerted) in plans.items():
        rows = week(hours=hours, alerted_hours=alerted)
        write_jsonl(FIXTURES / name, rows)
        built[name] = rows

    print("\nvote check against the reference model")
    expected = {
        "current-isolated.jsonl": (False, False),  # 1 vote  (ACS only)
        "current-short.jsonl": (True, False),      # 2 votes (ACS + short window)
        "current-both.jsonl": (True, True),        # 3 votes (ACS + both models)
    }
    bad = 0
    for name, want in expected.items():
        got = votes_for(artifact, built[name], "rosey-regrets")
        total = 1 + sum(got)
        ok = got == want
        bad += not ok
        print(
            f"  {'ok  ' if ok else 'FAIL'}  {name:26} "
            f"svm={got[0]!s:5} predictive={got[1]!s:5} -> {total} of 3"
            + ("" if ok else f"   expected svm={want[0]} predictive={want[1]}")
        )
    if bad:
        print(f"\n{bad} fixture(s) do not produce their documented vote count.")
        return 1
    print("\nAll fixtures produce their documented vote counts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
