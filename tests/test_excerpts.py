"""Synthetic transcript reads with no benchmark or host dependencies."""

import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from daymark_memory import Key, Layer, Memory
from daymark_memory.excerpts import conversation_excerpt
from daymark_memory.tools import MemoryTools


class Excerpts(unittest.TestCase):
    def setUp(self):
        self.first = "user: Need a quiet hotel."
        self.middle = "user: Correction, choose Riverside instead."
        self.last = "assistant: Already booked."
        self.text = "\n".join(
            [
                self.first,
                "assistant: " + "x" * 300,
                self.middle,
                "assistant: " + "y" * 300,
                self.last,
            ]
        )

    def test_restore_middle_without_losing_edges(self):
        self.assertNotIn(self.middle, self.text[:90] + self.text[-90:])
        part = conversation_excerpt(self.text, "Which hotel?", max_chars=180)
        self.assertEqual(part.text, "\n[...]\n".join([self.first, self.middle, self.last]))
        self.assertLessEqual(len(part.text), 180)
        self.assertEqual(
            [self.text[a:b] for a, b in part.spans], [self.first, self.middle, self.last]
        )

    def test_query_selects_between_middle_turns_in_original_order(self):
        for a, b in [("coffee", "piano"), ("钢琴", "咖啡")]:
            doc = "\n".join(
                [
                    "user: Hello",
                    "assistant: " + "x" * 180,
                    "user: " + a + " " + "a" * 43,
                    "assistant: " + "y" * 180,
                    "user: " + b + " " + "b" * 43,
                    "assistant: " + "z" * 180,
                ]
            )
            for query, other in [(a, b), (b, a)]:
                part = conversation_excerpt(doc, query, max_chars=110)
                self.assertIn(query, part.text)
                self.assertNotIn(other, part.text)
                self.assertTrue(part.text.endswith("[...]"))
                self.assertLessEqual(len(part.text), 110)

    def test_plain_text_short_and_hard_caps(self):
        for text in [self.text, "abc" * 210, "user: " + "D" * 160, "plain", ""]:
            for cap in (16, 17, 70, 90, 199, 6000):
                part = conversation_excerpt(text, "booking", max_chars=cap)
                self.assertLessEqual(len(part.text), cap)
                self.assertTrue(all(0 <= a < b <= len(text) for a, b in part.spans))
                self.assertTrue(
                    all(b < c for (_, b), (c, _) in zip(part.spans, part.spans[1:], strict=False))
                )
                if len(text) <= cap:
                    self.assertEqual(part.text, text)
                else:
                    self.assertIn("[...]", part.text)
        for cap in [True, 15, 0, -3, 22.1]:
            with self.assertRaises(ValueError):
                conversation_excerpt(self.text, "topic", max_chars=cap)

    def test_search_is_opt_in_bounded_and_scoped(self):
        now = datetime(2026, 1, 2, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as d:
            db = Memory(f"{d}/history", "a", clock=lambda: now)
            self.addCleanup(db.close)
            other = Memory(f"{d}/history", "b", clock=lambda: now)
            self.addCleanup(other.close)
            key = Key(Layer.FACT, "history", "trip")
            db.remember(
                key, self.text.replace("x" * 300, "x" * 1000), confirmed=True, source="call"
            )
            db.remember(
                Key(Layer.FACT, "history", "work"), "wrong", confirmed=True, source="secret"
            )
            other.remember(key, "private", confirmed=True, source="other")
            db.remember(Key(Layer.FACT, "other", "trip"), "hidden", confirmed=True, source="secret")
            tools = MemoryTools(db, "trip", facts={"history": "hotel booking"})
            self.assertEqual(tools.call("memory_search", query="hotel"), [])
            hits = tools.search_conversations("hotel", max_chars=180)
            self.assertEqual(len(hits), 1)
            self.assertIn(self.middle, hits[0]["value"])
            self.assertEqual(hits[0]["source"], "call")
            self.assertEqual(
                tools.search_conversations("hotel", known_at=now - timedelta(days=1)), []
            )
            self.assertEqual(tools.search_conversations("hotel", as_of=now - timedelta(days=1)), [])
            db.forget(key)
            self.assertEqual(tools.search_conversations("hotel"), [])

    def test_only_visible_facts_and_no_model_switch(self):
        db = Memory(":memory:", "a")
        self.addCleanup(db.close)
        facts = {str(i): "running" for i in range(5)}
        for name in facts:
            db.remember(Key(Layer.FACT, name, "fitness"), "5 km", confirmed=True, source=name)
        tools = MemoryTools(db, "fitness", facts=facts, tasks={"route": "running"})
        hits = tools.search_conversations("running")
        self.assertEqual(len(hits), 3)
        self.assertTrue(all(h["value"] == "5 km" for h in hits))
        with self.assertRaises(ValueError):
            tools.call("memory_search", query="running", max_chars=9000)
        for q in [None, "  ", "x" * 4097]:
            with self.assertRaises(ValueError):
                tools.search_conversations(q)

    def test_avoid_more_expensive_text_or_removing_the_only_reply(self):
        def counter(s):
            return len(s) + (500 if "Riverside" in s else 0)

        excerpt = conversation_excerpt(self.text, "hotel", max_chars=180, count_tokens=counter)
        self.assertEqual(excerpt.text, self.text[:86] + "\n[...]\n" + self.text[-87:])
        doc = "user: Where?\nassistant: Riverside" + "!" * 200
        self.assertIn("Riverside", conversation_excerpt(doc, "hotel", max_chars=100).text)

    def test_revision_time_and_expiration(self):
        t = datetime(2026, 1, 1, tzinfo=UTC)
        clock = [t]
        db = Memory(":memory:", "a", clock=lambda: clock[0])
        self.addCleanup(db.close)
        key = Key(Layer.FACT, "note", "trip")
        db.remember(key, "user: Red", confirmed=True, source="original")
        gateway = MemoryTools(db, "trip", facts={"note": "hotel"})
        hit = gateway.search_conversations("hotel")[0]
        clock[0] = t + timedelta(days=2)
        db.remember(
            key,
            "user: Blue",
            at=t,
            until=t + timedelta(days=3),
            replaces=hit["revision_id"],
            source="edit",
            confirmed=True,
        )
        self.assertEqual(gateway.search_conversations("hotel", known_at=t)[0]["source"], "original")
        self.assertEqual(gateway.search_conversations("hotel", as_of=t)[0]["value"], "user: Blue")
        self.assertEqual(gateway.search_conversations("hotel", as_of=t + timedelta(days=3)), [])

    def test_drop_optional_reply_before_reverting_the_entire_excerpt(self):
        doc = self.text.replace(self.middle, self.middle + "\nassistant: Extra detail")
        raw = conversation_excerpt(doc, "hotel", max_chars=200)
        self.assertIn("Extra detail", raw.text)
        partial = conversation_excerpt(
            doc, "hotel", max_chars=200, count_tokens=lambda s: len(s) + 500 * ("Extra detail" in s)
        )
        self.assertNotIn("Extra detail", partial.text)
        self.assertIn(self.middle, partial.text)
        self.assertIn(self.last, partial.text)
