import sqlite3
import unittest
from datetime import UTC, datetime

from daymark_memory import Memory
from daymark_memory.tools import MemoryTools
from daymark_memory.tracking import DailyTrack


class Tracking(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 2, tzinfo=UTC)
        self.m = Memory(":memory:", "alice", clock=lambda: self.now)
        self.addCleanup(self.m.close)
        self.t = DailyTrack(self.m, "school", "reading", "minutes")
        self.g = MemoryTools(self.m, "school", facts={}, tracks={"reading": "minutes"})

    def test_missing_zero_and_correction(self):
        first = self.t.record("2025-12-31", 20, source="a", confirmed=True)
        self.t.record("2026-01-01", 0, source="b", confirmed=True)
        old = self.now
        self.now = datetime(2026, 1, 4, tzinfo=UTC)
        self.t.record("2025-12-31", 35, source="fix", confirmed=True, replaces=first)
        self.t.record("2026-01-02", 10, source="late", confirmed=True)
        result = self.t.summary("2025-12-31", "2026-01-03")
        self.assertEqual(
            (result["total"], result["logged_days"], result["missing_days"]), (45, 3, 1)
        )
        prev = self.t.summary("2025-12-31", "2026-01-03", known_at=old)
        self.assertEqual((prev["total"], prev["logged_days"], prev["missing_days"]), (20, 2, 2))
        self.assertEqual(self.t.summary("2026-01-01", "2026-01-01")["total"], 0)
        self.assertIsNone(self.t.summary("2026-01-03", "2026-01-03")["total"])
        self.assertEqual(self.t.forget(), 4)
        self.assertIsNone(self.t.summary("2025-12-31", "2026-01-03", known_at=old)["total"])

    def test_invalid_or_conflicting_write(self):
        self.assertIsNone(self.t.record("2026-01-01", 1, source="a"))
        first = self.t.record("2026-01-01", 4, source="a", confirmed=True)
        with self.assertRaises(sqlite3.IntegrityError):
            self.t.record("2026-01-01", 5, source="b", confirmed=True)
        with self.assertRaises(ValueError):
            self.t.record("2026-01-02", 3, source="wrong date", replaces=first, confirmed=True)
        for value in [-1, True, 2.5]:
            with self.assertRaises(ValueError):
                self.t.record("2026-01-02", value, source="bad", confirmed=True)
        with self.assertRaises(ValueError):
            self.t.record("2026-01-03", 1, source="future", confirmed=True)

    def test_scope_unit_and_tool(self):
        self.t.record("2026-01-01", 5, source="a", confirmed=True)
        for scope, unit in [("school", "pages"), ("work", "minutes")]:
            self.assertIsNone(
                DailyTrack(self.m, scope, "reading", unit).summary("2026-01-01", "2026-01-02")[
                    "total"
                ]
            )
        kw = dict(name="reading", start_date="2026-01-01", end_date="2026-01-02")
        self.assertEqual(self.g.call("memory_read", **kw)["total"], 5)
        with self.assertRaises(PermissionError):
            self.g.call("memory_read", **dict(kw, name="other"))
        with self.assertRaises(ValueError):
            MemoryTools(self.m, "school", facts={}).call("memory_read", **kw)
        with self.assertRaises(ValueError):
            self.g.call("memory_read", name="reading", start_date="2026-01-01")
        with self.assertRaises(ValueError):
            self.g.call("memory_read", **kw, as_of="2026-01-02T00:00:00Z")
        with self.assertRaises(PermissionError):
            self.g.call("memory_forget", name="reading")
        for start, end in [("2026-01-02", "2026-01-01"), ("2024-01-01", "2026-01-01")]:
            with self.assertRaises(ValueError):
                self.t.summary(start, end)
