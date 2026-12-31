"""Deterministic temporal queries. All dates in March 2025 unless noted."""

import sqlite3
import unittest
from datetime import UTC, datetime, timedelta, timezone

from daymark_memory import Key, Layer, Memory


def day(d):
    return datetime(2025, 3, d, tzinfo=UTC)


class Temporal(unittest.TestCase):
    def setUp(self):
        self.now = day(1) - timedelta(days=7)
        self.m = Memory(":memory:", "alice", clock=lambda: self.now)
        self.addCleanup(self.m.close)
        self.key = Key(Layer.FACT, "city")
        self.write("北京")

    def write(self, value, **options):
        return self.m.remember(self.key, value, source="chat", confirmed=True, **options)

    def read(self, d, known=None):
        (row,) = self.m.prepare([self.key], as_of=day(d), known_at=day(known) if known else None)
        return row

    def late_report(self):
        self.now = day(15)
        self.write("杭州", at=day(1))
        return self.read(3).revision_id

    def test_t1_late_report(self):
        self.late_report()
        self.assertEqual(self.read(10, 10).value, "北京")
        self.assertEqual(self.read(10, 15).value, "杭州")
        self.assertEqual(self.read(10).recorded_at, day(15).isoformat(timespec="microseconds"))
        self.assertEqual(self.read(10).since, day(1).isoformat(timespec="microseconds"))

    def test_t2_correction(self):
        previous = self.late_report()
        self.now = day(18)
        self.write("杭州", at=day(5), replaces=previous)
        self.assertEqual(self.read(3, 17).value, "杭州")
        self.assertEqual(self.read(3, 18).value, "北京")
        self.assertEqual(self.read(5, 18).value, "杭州")
        self.assertNotEqual(self.read(5).revision_id, previous)
        with self.assertRaises(ValueError):
            self.write("深圳", at=day(6), replaces=previous)
        self.assertEqual(self.m.forget(self.key), 3)
        self.assertFalse(self.m.prepare([self.key], as_of=day(5), known_at=day(16)))

    def test_failed_correction_is_atomic(self):
        previous = self.late_report()
        self.now = day(16)
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("深圳", at=day(1) - timedelta(days=7), replaces=previous)
        self.assertEqual(self.read(3).revision_id, previous)
        with self.assertRaises(ValueError):
            self.m.remember(
                Key(Layer.FACT, "city", "work"),
                "深圳",
                source="chat",
                confirmed=True,
                replaces=previous,
            )
        self.assertEqual(self.read(3).revision_id, previous)

    def test_timezones_and_invalid_times(self):
        self.late_report()
        local = day(1).astimezone(timezone(timedelta(hours=8)))
        self.assertEqual(self.m.prepare([self.key], as_of=local)[0].value, "杭州")
        naive = datetime(2025, 3, 1)
        with self.assertRaises(ValueError):
            self.m.prepare([self.key], known_at=naive)
        with self.assertRaises(ValueError):
            self.write("深圳", at=naive)

    def test_t3_cancel_and_uncancelled_plans_never_promote(self):
        self.now = day(1)
        plan = self.m.plan(self.key, "杭州", at=day(10), source="chat", confirmed=True)
        self.assertEqual(self.m.plans(self.key)[0].revision_id, plan)
        self.assertEqual(self.read(15).value, "北京")
        self.now = day(5)
        self.assertFalse(self.m.cancel_plan(self.key, plan, source="chat"))
        self.assertTrue(self.m.cancel_plan(self.key, plan, source="chat", confirmed=True))
        self.assertEqual(self.m.plans(self.key, known_at=day(4))[0].value, "杭州")
        self.assertFalse(self.m.plans(self.key, known_at=day(5)))
        self.m.plan(self.key, "成都", at=day(10), source="chat", confirmed=True)
        self.now = day(15)
        self.assertEqual(self.m.prepare([self.key])[0].value, "北京")
        self.assertEqual(self.m.forget(self.key), 3)
        self.assertFalse(self.m.plans(self.key, known_at=day(4)))
        self.assertFalse(self.m.plans(self.key))

    def test_t4_temporary_override(self):
        self.key = Key(Layer.FACT, "diet", "travel")
        other = Key(Layer.FACT, "diet", "home")
        self.write("normal")
        self.m.remember(other, "home", source="chat", confirmed=True)
        self.write("vegan", at=day(2), until=day(6))
        self.assertEqual(self.read(1).value, "normal")
        self.assertEqual(self.read(2).value, "vegan")
        self.assertEqual(self.read(5).until, day(6).isoformat(timespec="microseconds"))
        self.assertEqual(self.read(6).value, "normal")
        self.assertEqual(self.m.prepare([other], as_of=day(3))[0].value, "home")
        with self.assertRaises(ValueError):
            self.write("invalid", at=day(5), until=day(5))

    def test_plan_guards(self):
        self.assertIsNone(self.m.plan(self.key, "杭州", source="chat", at=day(10)))
        self.assertFalse(self.m.plans(self.key))
        fact = self.read(2).revision_id
        with self.assertRaises(ValueError):
            self.m.cancel_plan(self.key, fact, source="chat", confirmed=True)
        plan = self.m.plan(self.key, "杭州", at=day(10), source="chat", confirmed=True)
        with self.assertRaises(ValueError):
            self.write("上海", at=day(10), replaces=plan)
        with self.assertRaises(ValueError):
            self.m.cancel_plan(
                Key(Layer.FACT, "city", "other"), plan, source="chat", confirmed=True
            )
        self.assertEqual(self.read(12).value, "北京")
        self.assertEqual(len(self.m.plans(self.key)), 1)

    def test_finish_clears_working_plans(self):
        key = Key(Layer.WORKING, "visit", "task")
        self.m.plan(key, "杭州", at=day(10), source="chat", confirmed=True)
        self.assertEqual(self.m.finish("task"), 1)
        self.assertFalse(self.m.plans(key))
