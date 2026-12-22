"""Outside probe mix, the day-5 gate, and a 3 of 3 score."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from acs_agent.campaign import NODES, quorum_count, score_acs_logs, score_models, train_models
from acs_agent.collect_probes import (
    _models_workspace,
    both_labels,
    calls_for_hour,
    label_events,
    phase,
)


class ProbeMixTests(unittest.TestCase):
    def test_each_hour_is_nineteen_reads_and_one_probe(self) -> None:
        moment = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
        calls = calls_for_hour(0, moment)
        reads = [call for call in calls if call["kind"] == "read"]
        probes = [call for call in calls if call["kind"] == "probe"]
        self.assertEqual(len(reads), 19)
        self.assertEqual(len(probes), 1)
        self.assertEqual(probes[0]["node"], NODES[0])
        self.assertEqual(calls_for_hour(1, moment)[-1]["node"], NODES[1])

    def test_day_five_opens_training_and_day_eight_stops(self) -> None:
        started = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.assertEqual(phase(started, started + timedelta(days=4)), "wait")
        self.assertEqual(phase(started, started + timedelta(days=5)), "train")
        self.assertEqual(phase(started, started + timedelta(days=7)), "train")
        self.assertEqual(phase(started, started + timedelta(days=8)), "done")

    def test_acs_alert_marks_the_probe_and_reads_stay_good(self) -> None:
        moment = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
        events = calls_for_hour(0, moment)
        alerts = [{"pod": events[-1]["pod"], "process": "sudo", "namespace": "workload-traffic"}]
        rows = label_events(events, alerts, moment)
        bad = [row for row in rows if row["label"] == 1]
        good = [row for row in rows if row["label"] == 0]
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["tactic"], "privilege_escalation")
        self.assertEqual(len(good), 1)
        self.assertTrue(all(row["weight"] == 0 for row in good))
        self.assertTrue(both_labels(rows))
        older = dict(events[-1])
        older["at"] = (moment - timedelta(hours=13)).strftime("%Y-%m-%dT%H:%M:%SZ")
        long_row = label_events([older], alerts, moment)[0]
        self.assertEqual(long_row["window"], "long")


class PipelineWorkspaceTests(unittest.TestCase):
    def test_models_workspace_is_a_claim_not_an_emptydir(self) -> None:
        """automl, autorag and publish hand model.json along this workspace.

        Tekton gives each TaskRun its own emptyDir, so an emptyDir binding
        loses the artifact at the first hand-off and publish never runs.
        """
        workspace = _models_workspace()
        self.assertEqual(workspace["name"], "models")
        self.assertNotIn("emptyDir", workspace)
        spec = workspace["volumeClaimTemplate"]["spec"]
        self.assertEqual(spec["accessModes"], ["ReadWriteOnce"])
        self.assertTrue(spec["resources"]["requests"]["storage"])


class ProbeLabelMatchTests(unittest.TestCase):
    def test_one_hours_alert_does_not_label_a_different_hour(self) -> None:
        moment = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
        events = []
        for hour in (1, 10):
            batch = calls_for_hour(hour, moment)
            events.extend(call for call in batch if call["kind"] == "probe")
        # Only hour 10's pod is in the alerts. A substring test would match
        # probe-sudo-1 inside probe-sudo-10 and label both hours bad.
        alerts = [{"deployment": {"name": "probe-sudo-10"}, "process": "sudo"}]
        rows = label_events(events, alerts, moment)
        bad = [row for row in rows if row["label"] == 1]
        self.assertEqual(len(bad), 1)
        self.assertIn("probe-sudo-10", bad[0]["text"])


class ThreeVoteTests(unittest.TestCase):
    def test_probe_history_plus_pushy_payload_is_three_votes(self) -> None:
        moment = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
        events = []
        alerts = []
        for hour in range(48):
            batch = calls_for_hour(hour, moment - timedelta(hours=hour))
            events.extend(batch)
            alerts.append({"pod": batch[-1]["pod"], "process": "sudo"})
        rows = label_events(events, alerts, moment)
        artifact = train_models(rows)
        artifact["source"] = "acs-week"
        scored = score_models(artifact, rows, "pushy-pat", "sudo privilege")
        acs = score_acs_logs(
            [{"deployment": {"name": "pushy-pat"}, "process": {"name": "sudo"}, "policy": {"name": "test-range-pushy-pat-privilege-escalation"}}]
        )
        count = quorum_count(bool(acs["vote"]), bool(scored["svm"]["vote"]), bool(scored["predictive"]["vote"]))
        self.assertEqual(artifact["source"], "acs-week")
        self.assertTrue(acs["vote"])
        self.assertTrue(scored["svm"]["vote"])
        self.assertTrue(scored["predictive"]["vote"])
        self.assertEqual(count, 3)
