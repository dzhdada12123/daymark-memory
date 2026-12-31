"""A host can bind a relative-date comparison to one authorized current hit."""

import unittest
from datetime import UTC, datetime, timedelta

from daymark_memory import Key, Layer, Memory
from daymark_memory.read_turn import ReadTurn
from daymark_memory.tools import MemoryTools


class ComparisonKeyTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2025, 1, 1, tzinfo=UTC)
        self.db = Memory(":memory:", "owner", clock=lambda: self.now)
        self.addCleanup(self.db.close)
        self.tools = MemoryTools(
            self.db, "home", facts={"tone": "邮件语气", "format": "邮件格式"}, active=True
        )
        self.question = "比较昨天和现在的邮件格式"
        self.now -= timedelta(days=5)
        self.save("tone", "old-tone")
        self.save("format", "standard")
        self.save("format", "other-scope", scope="work")
        self.now += timedelta(days=2)
        self.save("format", "temporary", until=self.now + timedelta(days=3))
        self.now += timedelta(days=3)
        self.save("tone", "modern")

    def save(self, name, value, scope="home", **kwargs):
        self.db.remember(
            Key(Layer.FACT, name, scope), value, source="audit-" + value, confirmed=True, **kwargs
        )

    def turn(self):
        return ReadTurn(self.tools, question=self.question, compare_days=True, compare_key="format")

    def test_multi_hit_only_fetches_history_for_bound_key(self):
        old = ReadTurn(self.tools, question=self.question, compare_days=True)
        before = old.read("memory_search", query="邮件")
        self.assertEqual(len(before.payload["facts"]), 2)
        self.assertNotIn("comparison", before.payload)
        turn = self.turn()
        hit = turn.read("memory_search", query="邮件")
        self.assertEqual(hit.payload["facts"], before.payload["facts"])
        self.assertEqual({f["text"] for f in hit.payload["facts"]}, {"standard", "modern"})
        prior = hit.payload["comparison"]
        self.assertEqual(prior["as_of"], "2024-12-31T00:00:00Z")
        self.assertEqual([(f["key"], f["text"]) for f in prior["facts"]], [("format", "temporary")])
        self.assertEqual(hit.sources, (*before.sources, "audit-temporary"))
        messages = str(turn.final_messages("s", self.question))
        for hidden in ("audit-", "old-tone", "other-scope"):
            self.assertNotIn(hidden, messages)

    def test_no_fallback_to_other_key_even_for_a_single_hit(self):
        for tool, args in [("memory_read", {"name": "tone"}), ("memory_search", {"query": "语气"})]:
            hit = self.turn().read(tool, **args)
            self.assertEqual(hit.sources, ("audit-modern",))
            self.assertNotIn("comparison", hit.payload)
        hit = self.turn().read("memory_read", name="format")
        self.assertEqual(hit.sources, ("audit-standard", "audit-temporary"))

    def test_only_host_can_bind_an_authorized_field(self):
        for key in ("outside", "", "  ", False, []):
            with self.assertRaises((PermissionError, ValueError)):
                ReadTurn(self.tools, question=self.question, compare_days=True, compare_key=key)
        with self.assertRaises(ValueError):
            ReadTurn(self.tools, question=self.question, compare_key="format")
        turn = self.turn()
        with self.assertRaises(ValueError):
            turn.read("memory_search", query="邮件", compare_key="tone")
        self.assertNotIn("compare_key", str(turn.schemas()))

    def test_no_pair_for_explicit_time_or_non_comparison(self):
        for k in ("as_of", "known_at"):
            hit = self.turn().read("memory_search", query="邮件", **{k: "2024-12-31"})
            self.assertNotIn("comparison", hit.payload)
        for self.question in (
            "昨天没空，现在邮件格式是什么？",
            "昨天和现在各自知道什么？",
            "不要对比昨天和现在",
        ):
            self.assertNotIn("comparison", self.turn().read("memory_search", query="邮件").payload)

    def test_no_comparison_when_no_current_hit_or_missing_version(self):
        self.db.forget(Key(Layer.FACT, "format", "home"))
        self.assertNotIn("comparison", self.turn().read("memory_search", query="邮件").payload)
        self.save("format", "just-added")
        hit = self.turn().read("memory_search", query="邮件")
        self.assertEqual(hit.payload["comparison"]["facts"], [])
        self.assertNotIn("audit-temporary", hit.sources)

    def test_compact_only_identical_bound_comparisons_and_keep_per_call_audit(self):
        turn = self.turn()
        first = turn.read("memory_search", query="邮件")
        second = turn.read("memory_search", query="邮件")
        self.assertEqual(first.sources, second.sources)
        self.assertIn("audit-temporary", second.sources)
        self.assertIsNone(turn.try_final_messages("s", self.question))
        text = turn.final_messages("s", self.question)[1]["content"]
        self.assertEqual(text.count("temporary"), 1)
        self.assertIn("modern", text)
        self.assertIn("standard", text)
        with self.assertRaises(RuntimeError):
            turn.read("memory_read", name="format")

    def test_partial_or_time_specific_results_are_never_lost(self):
        turn = self.turn()
        turn.read("memory_read", name="format")
        turn.read("memory_search", query="邮件")
        text = turn.final_messages("s", self.question)[1]["content"]
        self.assertEqual(text.count("temporary"), 2)
        self.assertIn("modern", text)
        for turn in [self.turn(), ReadTurn(self.tools, question=self.question, compare_days=True)]:
            for _ in range(2):
                turn.read("memory_read", name="format")
            turn.read("memory_read", name="format", known_at="2024-12-31")
            text = turn.final_messages("s", self.question)[1]["content"]
            self.assertEqual(text.count('"comparison"'), 2)
            self.assertIn("known_at", text)

    def test_no_binding_in_inactive_mode_and_no_history_for_mixed_procedures(self):
        off = MemoryTools(self.db, "home", facts={"format": "邮件格式"})
        with self.assertRaises(ValueError):
            ReadTurn(off, question=self.question, compare_days=True, compare_key="format")
        active = MemoryTools(
            self.db,
            "home",
            facts={"format": "邮件格式"},
            active=True,
            tracks={"run": "km"},
            tasks={"send": "邮件发送"},
        )
        turn = ReadTurn(active, question=self.question, compare_days=True, compare_key="format")
        mixed = turn.read("memory_search", query="邮件")
        self.assertIn("procedures", mixed.payload)
        self.assertIn("facts", mixed.payload)
        self.assertNotIn("comparison", mixed.payload)
        report = turn.read(
            "memory_read", name="run", start_date="2024-12-30", end_date="2024-12-31"
        )
        self.assertTrue(report.aggregate)
        self.assertNotIn("comparison", report.payload)
