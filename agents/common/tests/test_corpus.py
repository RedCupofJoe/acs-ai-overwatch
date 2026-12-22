"""Hourly good and bad corpus rows, and the seven-day stop."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from acs_agent.campaign import NODES
from acs_agent.generate_corpus import run


class CorpusTests(unittest.TestCase):
    def test_each_hour_writes_good_lines_and_one_bad_node(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            moment = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
            first = run(root, moment, days=7)
            self.assertEqual(first["status"], "appended")
            self.assertEqual(first["bad_node"], NODES[0])
            rows = [json.loads(line) for line in (root / "train.jsonl").read_text().splitlines()]
            good = [row for row in rows if row["label"] == 0]
            bad = [row for row in rows if row["label"] == 1]
            self.assertEqual(len(good), len(NODES) * 2)
            self.assertEqual({row["node"] for row in bad}, {NODES[0]})
            self.assertTrue(all(row["window"] in {"short", "long"} for row in rows))
            again = run(root, moment, days=7)
            self.assertEqual(again["added"], 0)

    def test_week_ends_without_more_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            start = datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)
            run(root, start, days=7)
            before = (root / "train.jsonl").read_text()
            done = run(root, start + timedelta(days=7), days=7)
            self.assertEqual(done["status"], "complete")
            self.assertEqual(done["added"], 0)
            self.assertEqual((root / "train.jsonl").read_text(), before)
            self.assertTrue((root / "complete").is_file())
