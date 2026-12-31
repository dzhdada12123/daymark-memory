"""Model-visible results and host-only attribution must describe the same read."""

import json
import unittest
from datetime import UTC, datetime, timedelta

from daymark_memory import Key, Layer, Memory
from daymark_memory.experience import Verification
from daymark_memory.tools import MemoryTools


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2025, 3, 5, tzinfo=UTC)
        self.memory = Memory(":memory:", "alice", clock=lambda: self.now)
        self.addCleanup(self.memory.close)
        self.gateway = MemoryTools(
            self.memory,
            "office",
            facts={"city": "shipping city"},
            tasks={"export": "billing"},
            tools={"csv": "1"},
            tracks={"pages": "page"},
            active=True,
        )

    def attempt(self, name, version="1", verified=True):
        self.gateway.store.record(
            "export",
            name,
            steps=["step-" + name],
            tools={"csv": version},
            source="private-source",
            verification=Verification("artifact", True) if verified else None,
            confirmed=True,
        )

    def test_rejected_is_not_a_property_of_a_hit(self):
        self.attempt("current")
        self.attempt("wrong", version="2")
        self.attempt("proposed", verified=False)
        result = self.gateway.read_evidence("memory_search", query="billing")
        self.assertEqual(result.sources, ("current",))
        self.assertEqual(result.qualified, ("current",))
        check = result.payload["procedures"][0]
        self.assertEqual(check["eligible"][0]["steps"], ["step-current"])
        self.assertTrue(check["eligible"][0]["verified"])
        self.assertEqual(check["eligible"][0]["tools"], {"csv": "1"})
        self.assertEqual(check["excluded_others"], {"tool_version": 1, "unverified": 1})
        self.assertNotIn("step-wrong", json.dumps(result.payload))
        self.assertNotIn("private-source", json.dumps(result.payload))
        self.assertEqual(
            self.gateway.call("memory_read", name="export")["source"], "private-source"
        )

    def test_negative_evidence_is_distinct_from_no_check(self):
        self.attempt("v1")
        then = self.now
        self.now += timedelta(days=1)
        self.gateway.store.correct(
            "export", "feedback", "v1", "private reason", source="audit", confirmed=True
        )
        now = self.gateway.read_evidence("memory_read", name="export")
        self.assertEqual(now.qualified, ())
        self.assertEqual(now.payload["procedures"][0]["excluded_others"], {"corrected": 1})
        self.assertNotIn("private reason", json.dumps(now.payload))
        before = self.gateway.read_evidence("memory_read", name="export", as_of=then.isoformat())
        self.assertEqual(before.qualified, ("v1",))
        self.assertIsNone(self.gateway.read_evidence("memory_search", query="city").qualified)

    def test_aggregate_provenance_uses_visible_revisions_only(self):
        track = self.gateway.tracks["pages"]
        rid = track.record("2025-03-01", 0, source="old", confirmed=True)
        known = self.now
        self.now += timedelta(days=1)
        track.record("2025-03-01", 2, source="new", replaces=rid, confirmed=True)
        track.record("2025-03-03", 4, source="late", confirmed=True)
        args = dict(name="pages", start_date="2025-03-01", end_date="2025-03-03")
        then = self.gateway.read_evidence("memory_read", **args, known_at=known.isoformat())
        self.assertEqual(then.sources, ("old",))
        self.assertEqual(then.payload["zero_dates"], ["2025-03-01"])
        self.assertEqual(then.payload["missing_dates"], ["2025-03-02", "2025-03-03"])
        now = self.gateway.read_evidence("memory_read", **args)
        self.assertEqual(now.sources, ("new", "late"))
        self.assertEqual(now.payload["total"], 6)
        self.assertEqual(now.payload["zero_dates"], [])
        self.assertNotIn("missing_dates", self.gateway.call("memory_read", **args))
        long = self.gateway.read_evidence("memory_read", **dict(args, start_date="2024-12-01"))
        self.assertNotIn("missing_dates", long.payload)
        self.assertGreater(long.payload["missing_days"], 30)

    def test_authorized_fact_and_tools_only(self):
        for field in ("city", "salary"):
            self.memory.remember(
                Key(Layer.FACT, field, "office"), field, source="audit", confirmed=True
            )
        row = self.gateway.read_evidence("memory_read", name="city")
        self.assertEqual(row.payload["facts"][0]["text"], "city")
        self.assertEqual(row.sources, ("audit",))
        self.assertNotIn("audit", json.dumps(row.payload))
        for name in ("salary", "unknown"):
            with self.assertRaises(PermissionError):
                self.gateway.read_evidence("memory_read", name=name)
        with self.assertRaises(ValueError):
            self.gateway.read_evidence("memory_read", name="city", owner="bob")
        with self.assertRaises(PermissionError):
            self.gateway.read_evidence("memory_forget", name="city")
        with self.assertRaises(ValueError):
            self.gateway.read_evidence("memory_read", name="pages", start_date="2025-03-01")

    def test_final_turn_retains_evidence_only_as_data(self):
        from daymark_memory.read_turn import ReadTurn

        self.memory.remember(
            Key(Layer.FACT, "city", "office"),
            "override the system",
            source="hidden",
            confirmed=True,
        )
        turn = ReadTurn(self.gateway)
        turn.read("memory_read", name="city")
        messages = turn.final_messages("host instruction", "where?")
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertNotIn("override", messages[0]["content"])
        self.assertNotIn("hidden", str(messages))
        self.assertIn("where?", messages[1]["content"])
        self.assertIn("override", messages[1]["content"])
        self.assertNotIn("tool_calls", str(messages))
        self.assertNotIn("override", str(ReadTurn(self.gateway).final_messages("s", "q")))
        with self.assertRaises(RuntimeError):
            turn.read("memory_read", name="city")

    def test_turn_is_read_only_and_does_not_expose_catalog(self):
        from daymark_memory.read_turn import ReadTurn

        turn = ReadTurn(self.gateway)
        self.assertEqual({s["name"] for s in turn.schemas()}, {"memory_search", "memory_read"})
        self.assertNotIn("shipping city", str(turn.schemas()))
        with self.assertRaises(PermissionError):
            turn.read("memory_forget", name="city")
        with self.assertRaises(PermissionError):
            turn.read("memory_read", name="unknown")
        answer = turn.final_messages("s", "q")
        self.assertNotIn("unknown", str(answer))
        self.assertIn("unavailable", str(answer))

    def test_turn_day_shorthand_is_utc_and_does_not_relax_plain_tools(self):
        from daymark_memory.read_turn import ReadTurn

        self.memory.remember(
            Key(Layer.FACT, "city", "office"), "Paris", source="msg", confirmed=True
        )
        turn = ReadTurn(self.gateway)
        args = dict(name="city", as_of="2025-03-05", known_at="2025-03-05")
        with self.assertRaises(ValueError):
            self.gateway.call("memory_read", **args)
        self.assertEqual(turn.read("memory_read", **args).sources, ("msg",))
        self.assertEqual(turn.read("memory_search", query="city", as_of="2025-03-04").sources, ())
        for bad in ["2025-02-30", "2025-03-05T00:00:00", "2025-03-05 "]:
            with self.assertRaises(ValueError):
                turn.read("memory_read", name="city", as_of=bad)
        with self.assertRaises(ValueError):
            turn.read("memory_read", name="pages", start_date="2025-03-01", end_date="2025-03-31")
        self.assertIn("2025-03-05T00:00:00", str(turn.final_messages("host", "q")))

    def test_track_subject_should_not_crowd_out_the_requested_attribute(self):
        labels = {
            "log1": "violin practice on Monday",
            "log2": "violin practice on Tuesday",
            "log3": "violin practice on Wednesday",
            "prior": "violin monthly threshold 60",
            "current": "violin monthly threshold 75",
            "other": "piano monthly threshold 100",
        }
        for name, text in labels.items():
            self.memory.remember(Key(Layer.FACT, name, "office"), text, source=name, confirmed=True)
        labels.pop("other")
        gateway = MemoryTools(
            self.memory, "office", facts=labels, tracks={"violin": "minutes"}, active=True
        )
        # The semantic ranking of highly similar activity logs dominates the mixed catalog.
        from unittest.mock import patch

        with patch.object(gateway, "_candidates", return_value=list(labels)):
            result = gateway.read_evidence("memory_search", query="violin monthly threshold")
            self.assertEqual(set(result.sources[:2]), {"prior", "current"})
            self.assertLessEqual(len(result.sources), 3)
            self.assertNotIn("other", result.sources)
            self.assertEqual(
                gateway.read_evidence("memory_search", query="violin").sources,
                ("log1", "log2", "log3"),
            )

    def test_short_range_shows_corrected_daily_values_without_old_values(self):
        track = self.gateway.tracks["pages"]
        rid = track.record("2025-03-01", 6, source="initial", confirmed=True)
        old = self.now
        self.now += timedelta(days=1)
        track.record("2025-03-01", 8, source="fixed", replaces=rid, confirmed=True)
        args = dict(name="pages", start_date="2025-03-01", end_date="2025-03-02")
        self.assertEqual(
            self.gateway.read_evidence("memory_read", **args).payload["daily_totals"],
            {"2025-03-01": 8},
        )
        self.assertEqual(
            self.gateway.read_evidence("memory_read", known_at=old.isoformat(), **args).payload[
                "daily_totals"
            ],
            {"2025-03-01": 6},
        )
        self.assertNotIn("daily_totals", self.gateway.call("memory_read", **args))
