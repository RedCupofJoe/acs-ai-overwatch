"""The committed score windows must agree with a real captured model.

The fixtures and the collector used to live in different feature spaces. The
fixtures emitted `recon`, `lateral` and `auth_failure`; the collector only
ever emits `recon` and `privilege_escalation`. A model trained on a real week
therefore had zero weight on everything the fixtures contained, scored
`current-both` at p=0.027, and voted no -- so `quorum.sh lockdown`, documented
as the three-vote path "after source: acs-week is published", returned 2 of 3.

These tests pin each fixture to the vote count the README advertises, scored
against a model trained the way day-5 collection trains one. Regenerate the
fixtures with scripts/generate-predictive-artifacts.py if they need to change.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from acs_agent.campaign import (
    TACTICS,
    quorum_count,
    score_acs_logs,
    score_models,
    train_models,
)
from acs_agent.collect_probes import calls_for_hour, label_events

FIXTURES = Path(__file__).resolve().parent.parent.parent / "predictive" / "fixtures"
MODELS = Path(__file__).resolve().parent.parent.parent / "predictive" / "models"
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)

# What the README promises for each quorum.sh subcommand.
DOCUMENTED_VOTES = {
    "current-isolated.jsonl": 1,
    "current-short.jsonl": 2,
    "current-both.jsonl": 3,
}


def captured_model() -> dict:
    """A model trained exactly as day-5 collection would train one."""
    events: list[dict] = []
    alerts: list[dict] = []
    for hour in range(120):
        batch = calls_for_hour(hour, NOW - timedelta(hours=hour))
        events.extend(batch)
        alerts.append({"deployment": {"name": batch[-1]["pod"]}, "process": "sudo"})
    artifact = train_models(label_events(events, alerts, NOW))
    artifact["source"] = "acs-week"
    return artifact


def load(name: str) -> list[dict]:
    return [
        json.loads(line)
        for line in (FIXTURES / name).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class FixtureVoteTests(unittest.TestCase):
    def test_each_fixture_produces_its_documented_vote_count(self) -> None:
        model = captured_model()
        acs = score_acs_logs(
            [{"deployment": {"name": "rosey-regrets"}, "process": {"name": "nmap"}}]
        )
        self.assertTrue(acs["vote"], "the ACS vote is the one that is always present")
        for name, want in DOCUMENTED_VOTES.items():
            with self.subTest(fixture=name):
                scored = score_models(model, load(name), "rosey-regrets", "nmap recon")
                got = quorum_count(
                    acs["vote"], scored["svm"]["vote"], scored["predictive"]["vote"]
                )
                self.assertEqual(
                    got,
                    want,
                    f"{name} scored {got} of 3 against a captured model, "
                    f"README documents {want}",
                )

    def test_fixtures_use_only_tactics_the_collector_emits(self) -> None:
        """A tactic no producer emits is a permanently-zero feature."""
        emitted = {"recon", "privilege_escalation"}
        self.assertTrue(emitted <= set(TACTICS))
        for name in DOCUMENTED_VOTES:
            with self.subTest(fixture=name):
                used = {row.get("tactic") for row in load(name)}
                self.assertTrue(
                    used <= emitted,
                    f"{name} uses {sorted(used - emitted)}, which nothing produces",
                )


class ReferenceModelTests(unittest.TestCase):
    def test_reference_model_is_usable_and_honestly_labelled(self) -> None:
        artifact = json.loads((MODELS / "reference-week.json").read_text(encoding="utf-8"))
        self.assertIn("svm", artifact)
        self.assertIn("predictive", artifact)
        # Path D's gate accepts this source; it must not claim to be a capture.
        self.assertEqual(artifact["source"], "acs-week-reference")
        self.assertEqual(len(artifact["predictive"]["weights"]), len(TACTICS))

    def test_reference_model_reaches_three_votes_on_the_lockdown_window(self) -> None:
        """Path D depends on this model, so it has to carry the campaign."""
        artifact = json.loads((MODELS / "reference-week.json").read_text(encoding="utf-8"))
        scored = score_models(
            artifact, load("current-both.jsonl"), "rosey-regrets", "sudo privilege"
        )
        self.assertTrue(scored["svm"]["vote"])
        self.assertTrue(scored["predictive"]["vote"])
