"""X1–X4 and additional boundary checks, using deterministic host time."""

import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from daymark_memory import Key, Layer, Memory
from daymark_memory.experience import Verification


def day(n):
    return datetime(2026, 3, n, tzinfo=UTC)


class RecallTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "demo.db"
        self.now = day(1)
        self.m = Memory(self.path, "alice", clock=lambda: self.now)
        self.addCleanup(self.m.close)
        self.s = self.m.experiences("office")
        self.fmt = Key(Layer.FACT, "format", "office")

    def add(self, event_id="old", version="1", **opts):
        opts.setdefault("verification", Verification("artifact", True))
        self.s.record(
            "invoice",
            event_id,
            steps=["group", "export"],
            tools={"export": version},
            source="host",
            confirmed=True,
            **opts,
        )

    def recall(self, version="1", **kw):
        return self.s.recall("invoice", tools={"export": version}, **kw)

    def preference(self, value):
        self.m.remember(self.fmt, value, source="chat", confirmed=True)
        return self.m.prepare([self.fmt])[0]

    def test_x1_fallback_to_compatible_version(self):
        self.add("supported", version="2")
        self.now = day(2)
        self.add("obsolete")
        result = self.recall("2", limit=1)
        self.assertEqual([e.event_id for e in result.matches], ["supported"])
        self.assertEqual(result.excluded, {"tool_version": 1})
        self.assertEqual(self.s.recall("invoice", tools={}).excluded, {"tool_missing": 2})

    def test_x2_preference_change(self):
        self.add(preference=self.preference("CSV"))
        self.now = day(3)
        self.preference("Excel")
        self.assertFalse(self.recall().matches)
        self.assertEqual(self.recall().excluded, {"preference": 1})
        self.assertEqual(self.recall(as_of=day(2)).matches[0].event_id, "old")
        self.add("new", preference=self.m.prepare([self.fmt])[0])
        self.assertEqual([e.event_id for e in self.recall().matches], ["new"])

    def test_x3_no_cross_scope_details(self):
        self.add()
        other = Memory(self.path, "bob", clock=lambda: self.now)
        self.addCleanup(other.close)
        for s in (other.experiences("office"), self.m.experiences("other")):
            self.assertFalse(s.history("invoice"))
            self.assertEqual(s.recall("invoice", tools={}), s.recall("empty", tools={}))
            self.assertEqual(s.forget("invoice"), 0)
        self.assertEqual(len(self.recall().matches), 1)

    def test_x4_expiry_and_no_fallback_to_unverified(self):
        self.add(until=day(2))
        self.add("pending", verification=None)
        self.add("bad", verification=Verification("artifact", False, "missing"))
        self.now = day(2)
        self.assertFalse(self.recall().matches)
        self.assertEqual(self.recall().excluded, {"expired": 1, "unverified": 1, "failure": 1})
        self.assertEqual(len(self.recall(as_of=day(1)).matches), 1)

    def test_late_event_and_correction(self):
        self.now = day(3)
        self.add(at=day(1))
        self.assertFalse(self.recall(known_at=day(2)).matches)
        self.assertFalse(self.recall(known_at=day(2)).excluded)
        self.assertEqual(len(self.recall(as_of=day(1)).matches), 1)
        self.now = day(4)
        self.s.correct("invoice", "edit", "old", "use department", source="chat", confirmed=True)
        self.assertFalse(self.recall().matches)
        self.assertEqual(self.recall().excluded, {"corrected": 1})
        self.assertEqual(len(self.recall(known_at=day(3)).matches), 1)
        self.assertEqual(len(self.recall(as_of=day(2)).matches), 1)
        self.s.forget("invoice")
        self.assertFalse(self.recall(known_at=day(3)).matches)

    def test_known_at_applies_to_preference_and_attempt(self):
        self.add(preference=self.preference("CSV"))
        self.now = day(5)
        self.m.remember(self.fmt, "Excel", at=day(2), source="chat", confirmed=True)
        self.assertFalse(self.recall(as_of=day(3)).matches)
        self.assertEqual(len(self.recall(as_of=day(3), known_at=day(3)).matches), 1)

    def test_required_preference_and_order(self):
        self.add("first")
        self.now = day(2)
        self.add("last")
        self.assertFalse(self.recall(require_preference="format").matches)
        self.assertEqual(self.recall(limit=1).matches[0].event_id, "last")
        self.assertEqual(len(self.recall(as_of=day(1)).matches), 1)
        with self.assertRaises(ValueError):
            self.recall(limit=0)
        with self.assertRaises(ValueError):
            self.recall(as_of=datetime(2026, 1, 1))
