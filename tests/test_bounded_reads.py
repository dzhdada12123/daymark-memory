"""Completeness guards for opt-in short reports and current-state checks."""

import json
import unittest
from datetime import UTC, datetime

from daymark_memory import Key, Layer, Memory
from daymark_memory.read_turn import ReadTurn
from daymark_memory.tools import MemoryTools


class BoundedReadTests(unittest.TestCase):
    def setUp(self):
        self.db = Memory(":memory:", "alice", clock=lambda: datetime(2025, 2, 5, tzinfo=UTC))
        self.addCleanup(self.db.close)
        for name in ("city", "currency"):
            self.db.remember(Key(Layer.FACT, name, "home"), name, source=name, confirmed=True)
        self.facts = dict(city="城市", currency="货币")
        self.gw = MemoryTools(self.db, "home", facts=self.facts, tracks={"散步": "步"})
        self.gw.tracks["散步"].record("2025-01-01", 0, source="hidden-id", confirmed=True)
        self.gw.tracks["散步"].record("2025-01-07", 20, source="day7", confirmed=True)
        self.args = dict(name="散步", start_date="2025-01-01", end_date="2025-01-03")

    def test_zero_day_is_observed_and_no_new_read(self):
        turn = ReadTurn(self.gw)
        evidence = turn.read("memory_read", **dict(self.args, end_date="2025-01-01"))
        self.assertEqual(evidence.sources, ("hidden-id",))
        self.assertIsNone(turn.try_final_messages("s", "q"))
        self.assertIsNone(turn.try_final_messages("s", "q", batch="all_facts"))
        self.gw.read_evidence = self.fail
        msgs = turn.try_final_messages("s", "q", batch="progress")
        self.assertNotIn("hidden-id", str(msgs))
        data = json.loads(msgs[1]["content"].splitlines()[1])[0]["result"]
        self.assertEqual(data["daily_totals"], {"2025-01-01": 0})
        self.assertEqual(data["missing_dates"], [])
        with self.assertRaises(RuntimeError):
            turn.read("memory_read", **self.args)

    def test_empty_long_mixed_or_failed_reads_stay_open(self):
        for kind in ("long", "missing", "mixed", "error", "clarify"):
            turn = ReadTurn(self.gw, question="请记住" if kind == "clarify" else "")
            args = dict(self.args, start_date="2025-01-07", end_date="2025-01-09")
            if kind == "long":
                args["end_date"] = "2025-01-21"
            if kind == "missing":
                args["start_date"] = "2025-01-08"
            if kind == "mixed":
                turn.read("memory_read", name="city")
            if kind == "error":
                with self.assertRaises(ValueError):
                    turn.read("memory_read", name="散步")
            turn.read("memory_read", **args)
            self.assertIsNone(turn.try_final_messages("s", "q", batch="progress"), kind)
            turn.read("memory_read", name="city")

    def test_cutoff_only_needs_a_matching_current_range(self):
        self.args.update(start_date="2025-01-07", end_date="2025-01-09")
        turn = ReadTurn(self.gw)
        turn.read("memory_read", **self.args, known_at="2025-02-05")
        self.assertIsNone(turn.try_final_messages("s", "q", batch="progress"))
        turn.read("memory_read", **dict(self.args, end_date="2025-01-10"))
        self.assertIsNone(turn.try_final_messages("s", "q", batch="progress"))
        turn.read("memory_read", **self.args)
        msgs = turn.try_final_messages("s", "q", batch="progress")
        self.assertIn("2025-02-05T00:00:00Z", msgs[1]["content"])
        self.assertEqual(len(json.loads(msgs[1]["content"].splitlines()[1])), 3)

    def test_require_current_catalog(self):
        turn = ReadTurn(MemoryTools(self.db, "home", facts=self.facts))
        for n in ("city", "city"):
            turn.read("memory_read", name=n)
            self.assertIsNone(turn.try_final_messages("s", "q", batch="all_facts"))
        turn.read("memory_read", name="currency")
        output = turn.try_final_messages("s", "q", batch="all_facts")
        self.assertEqual(len(json.loads(output[1]["content"].splitlines()[1])), 2)

    def test_no_cross_mode_fallback(self):
        turn = ReadTurn(MemoryTools(self.db, "home", facts=self.facts))
        turn.read("memory_read", name="city")
        self.assertIsNone(turn.try_final_messages("s", "q", batch="progress"))
        with self.assertRaises(ValueError):
            turn.try_final_messages("s", "q", batch="unknown")
        self.assertTrue(turn.try_final_messages("s", "q"))

    def test_missing_and_explicit_zero_keep_normal_context(self):
        turn = ReadTurn(self.gw)
        turn.read("memory_read", **self.args)
        self.assertIsNone(turn.try_final_messages("s", "q", batch="progress"))
        data = turn.final_messages("s", "q")[1]["content"]
        self.assertIn('"zero_dates":["2025-01-01"]', data)
        self.assertIn('"missing_dates":["2025-01-02","2025-01-03"]', data)

    def test_non_overlapping_current_reads_stay_open(self):
        turn = ReadTurn(MemoryTools(self.db, "home", facts=self.facts))
        for name in self.facts:
            turn.read("memory_read", name=name)
        self.assertIsNone(turn.try_final_messages("s", "q", batch="all_facts"))
        turn.read("memory_read", name="city")
        self.assertTrue(turn.try_final_messages("s", "q", batch="all_facts"))
