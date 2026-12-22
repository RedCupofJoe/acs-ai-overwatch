"""Quorum, model cuts, and cooldown rules."""

from __future__ import annotations

import unittest

from acs_agent.campaign import (
    NODES,
    TACTICS,
    QuorumBook,
    alerting_node_from_payload,
    builder_targets_for_alert,
    counts_for,
    quorum_count,
    score_acs_logs,
    score_models,
    train_models,
)


def _line(node: str, window: str, tactic: str, label: int, text: str) -> dict:
    return {
        "node": node,
        "window": window,
        "tactic": tactic,
        "label": label,
        "text": text,
        "weight": 4 if label else 0,
    }


def _quiet(node: str, window: str, bucket: str = "current") -> dict:
    line = _line(node, window, "recon", 0, f"{node} {window} quiet baseline telemetry")
    line["bucket"] = bucket
    return line


def _hot(node: str, window: str, bucket: str = "current") -> list[dict]:
    lines = [
        _line(node, window, "lateral", 1, f"{node} {window} lateral movement across nodes"),
        _line(node, window, "recon", 1, f"{node} {window} nmap scan"),
        _line(node, window, "auth_failure", 1, f"{node} {window} credential access"),
    ]
    for line in lines:
        line["bucket"] = bucket
    return lines


def _training_logs() -> list[dict]:
    logs: list[dict] = []
    for node in NODES:
        for window in ("short", "long"):
            logs.append(_quiet(node, window, "normal"))
            logs.extend(_hot(node, window, "attack"))
    return logs


def _score_logs(short_hot: set[str], long_hot: set[str]) -> list[dict]:
    logs: list[dict] = []
    for node in NODES:
        logs.extend(_hot(node, "short") if node in short_hot else [_quiet(node, "short")])
        logs.extend(_hot(node, "long") if node in long_hot else [_quiet(node, "long")])
    return logs


class ModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.artifact = train_models(_training_logs())

    def test_peer_average_excludes_alerting_node_and_uses_seventy(self) -> None:
        peers = [node for node in NODES if node != "rosey-regrets"]
        scored = score_models(self.artifact, _score_logs(set(peers), set()), "rosey-regrets", "nmap")
        self.assertGreaterEqual(scored["svm"]["probability"], 0.70)
        self.assertTrue(scored["svm"]["vote"])
        self.assertLess(scored["predictive"]["probability"], 0.70)
        self.assertFalse(scored["predictive"]["vote"])
        origin = next(item for item in scored["svm"]["nodes"] if item["node"] == "rosey-regrets")
        peer_values = [item["probability"] for item in scored["svm"]["nodes"] if item["node"] != "rosey-regrets"]
        self.assertNotEqual(scored["svm"]["probability"], origin["probability"])
        self.assertAlmostEqual(scored["svm"]["probability"], sum(peer_values) / len(peer_values), places=3)

    def test_quiet_peers_stay_under_the_cut(self) -> None:
        scored = score_models(self.artifact, _score_logs({"rosey-regrets"}, {"rosey-regrets"}), "rosey-regrets")
        self.assertFalse(scored["svm"]["vote"])
        self.assertFalse(scored["predictive"]["vote"])

    def test_both_windows_vote_yes_when_peers_are_hot(self) -> None:
        peers = set(NODES) - {"rosey-regrets"}
        scored = score_models(self.artifact, _score_logs(peers, peers), "rosey-regrets", "lateral nmap")
        self.assertTrue(scored["svm"]["vote"])
        self.assertTrue(scored["predictive"]["vote"])
        self.assertTrue(scored["evidence"])


class AcsVoteTests(unittest.TestCase):
    def test_single_scanner_is_a_yes(self) -> None:
        vote = score_acs_logs([{"deployment": {"name": "rosey-regrets"}, "process": "nmap"}])
        self.assertTrue(vote["vote"])
        self.assertGreaterEqual(vote["confidence"], 0.70)

    def test_empty_logs_stay_under_the_cut(self) -> None:
        vote = score_acs_logs([{"deployment": {"name": "helpful-hank"}, "process": "python"}])
        self.assertFalse(vote["vote"])
        self.assertLess(vote["confidence"], 0.70)

    def test_pushy_pat_sudo_is_a_yes_and_has_no_builder_targets(self) -> None:
        payload = {
            "alert": {
                "deployment": {"name": "pushy-pat"},
                "process": {"name": "sudo"},
                "policy": {"name": "test-range-pushy-pat-privilege-escalation"},
            }
        }
        vote = score_acs_logs([payload["alert"]])
        self.assertTrue(vote["vote"])
        self.assertEqual(alerting_node_from_payload(payload), "pushy-pat")
        self.assertEqual(builder_targets_for_alert(payload), [])
        self.assertIsNone(builder_targets_for_alert({"alert": {"deployment": {"name": "rosey-regrets"}}}))
        self.assertIn("privilege_escalation", TACTICS)
        self.assertIn("pushy-pat", NODES)
        self.assertEqual(counts_for([{"tactic": "privilege_escalation", "weight": 4}])["privilege_escalation"], 4)


class QuorumTests(unittest.TestCase):
    def test_vote_counts(self) -> None:
        self.assertEqual(quorum_count(True, False, False), 1)
        self.assertEqual(quorum_count(True, True, False), 2)
        self.assertEqual(quorum_count(True, True, True), 3)
        self.assertEqual(quorum_count(False, False, False), 0)

    def test_one_vote_rebuilds_immediately(self) -> None:
        book = QuorumBook()
        started = book.open(1, "rosey-regrets", now=0)
        self.assertEqual(started, ["rebuild"])
        self.assertNotIn("topology", book.plans)

    def test_two_votes_refuse_topology(self) -> None:
        book = QuorumBook()
        book.open(2, "rosey-regrets", now=0)
        self.assertEqual(book.plans["rebuild"].status, "running")
        self.assertEqual(book.approve("topology"), "missing")
        self.assertEqual(book.approve("posture"), "running")

    def test_three_vote_notice_names_both_plans_and_time_left(self) -> None:
        book = QuorumBook()
        book.open(3, "rosey-regrets", now=0, cooldown_seconds=1800)
        text = book.notice(120)
        self.assertIn("28 minutes left", text)
        self.assertIn("quarantine", text.lower())
        self.assertIn("Approve", text)
        self.assertIn("cancel", text.lower())
        self.assertIn("does not run at zero", text)

    def test_approval_starts_one_plan_and_leaves_the_other_counting(self) -> None:
        book = QuorumBook()
        book.open(3, "rosey-regrets", now=0, cooldown_seconds=1800)
        self.assertEqual(book.approve("topology"), "running")
        self.assertEqual(book.plans["quarantine"].status, "pending")
        self.assertEqual(book.tick(1800), ["quarantine"])

    def test_cancel_one_plan_leaves_the_other(self) -> None:
        book = QuorumBook()
        book.open(3, "rosey-regrets", now=0, cooldown_seconds=1800)
        self.assertEqual(book.cancel("topology"), "cancelled")
        self.assertEqual(book.tick(1800), ["quarantine"])
        self.assertEqual(book.plans["topology"].status, "cancelled")

    def test_cancel_while_running_stops_that_plan(self) -> None:
        book = QuorumBook()
        book.open(3, "rosey-regrets", now=0, cooldown_seconds=1800)
        book.approve("quarantine")
        self.assertEqual(book.cancel("quarantine"), "cancelled")
        self.assertEqual(book.tick(1800), [])

    def test_quarantine_runs_at_zero_without_approval(self) -> None:
        book = QuorumBook()
        book.open(3, "rosey-regrets", now=0, cooldown_seconds=30)
        self.assertEqual(book.tick(30), ["quarantine"])
        self.assertEqual(book.plans["topology"].status, "expired")

    def test_early_quarantine_does_not_run_again_at_zero(self) -> None:
        book = QuorumBook()
        book.open(3, "rosey-regrets", now=0, cooldown_seconds=30)
        book.approve("quarantine")
        self.assertEqual(book.tick(30), [])
        self.assertEqual(book.plans["quarantine"].status, "running")

    def test_robust_plan_stays_idle_at_zero_without_approval(self) -> None:
        book = QuorumBook()
        book.open(3, "sneaky-sam", now=0, cooldown_seconds=10)
        book.tick(10)
        self.assertEqual(book.plans["topology"].status, "expired")


if __name__ == "__main__":
    unittest.main()
