"""Behavioral tests for opt-in, question-aware fact reads."""

import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from daymark_memory import Key, Layer, Memory
from daymark_memory.read_turn import ReadTurn
from daymark_memory.tools import MemoryTools


class TemporalTurnTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2024, 2, 27, tzinfo=UTC)
        self.store = Memory(":memory:", "owner", clock=lambda: self.now)
        self.addCleanup(self.store.close)
        self.key = Key(Layer.FACT, "desk", "home")
        self.gw = MemoryTools(
            self.store, "home", facts={"desk": "工位", "floor": "工位楼层"}, active=True
        )
        self.save("base")
        self.save("first-floor", name="floor")
        self.now = datetime(2024, 2, 29, 12, tzinfo=UTC)
        end = datetime(2024, 3, 1, tzinfo=UTC)
        self.save("late", until=end)
        self.now = datetime(2024, 2, 29, 18, 15, tzinfo=UTC)
        self.save("evening", until=end)
        self.now = datetime(2024, 3, 1, 10, tzinfo=UTC)

    def save(self, value, name="desk", **kw):
        self.store.remember(
            Key(Layer.FACT, name, "home"), value, source=value, confirmed=True, **kw
        )

    def turn(self, question):
        return ReadTurn(self.gw, question=question, temporal=True, compare_key="desk")

    def test_expiry_and_hour_precision_for_bound_key(self):
        for phrase, clock, value in [
            ("昨天", "00:00", "base"),
            ("昨日零点", "00:00", "base"),
            ("前天", "00:00", "base"),
            ("昨天18时", "18:00", "late"),
            ("昨儿个傍晚六点", "18:00", "late"),
            ("昨天 UTC 18:15", "18:15", "evening"),
            ("昨天下午6点14分", "18:14", "late"),
        ]:
            with self.subTest(phrase=phrase):
                t = self.turn(f"请比较{phrase}和现在的工位。")
                result = t.read("memory_search", query="工位")
                old = result.payload["comparison"]
                day = "28" if phrase == "前天" else "29"
                self.assertEqual(old["as_of"], f"2024-02-{day}T{clock}:00Z")
                self.assertEqual([f["text"] for f in old["facts"]], [value])
                self.assertEqual(t.last_times, {})
                self.assertIn(value, result.sources)

    def test_declines_ambiguous_or_unrequested_history(self):
        for q in (
            "不必比较昨天和现在",
            "昨天和今天都忙，当前只查工位，不回查旧值",
            "不调历史，只看昨天对比表里的当前工位",
            "现在跟昨天的比较不重要，只给现值",
            "昨天加班，现在工位在哪",
            "请比较昨天晚上与现在",
            "比较昨天25点与今天",
            "比较昨天18:60和今天",
            "比较昨天18:12:03和现在",
            "比较昨天和前天与现在",
            "比较昨天当地时间九点和现在",
            "昨天上午和现在对比",
            "比较昨天北京时间18点和现在",
            "比较昨天18点和昨天20点与现在",
            "对比昨天和现在，当时知道什么？",
            "比较昨天 UTC+8 早上六点和今天",
            "昨天和今天的对比表已作废，当前工位是？",
        ):
            with (
                self.subTest(q=q),
                patch.object(self.gw, "read_evidence", wraps=self.gw.read_evidence) as read,
            ):
                result = self.turn(q).read("memory_read", name="desk")
                self.assertEqual(read.call_count, 1)
                self.assertEqual(result.sources, ("base",))
                self.assertNotIn("comparison", result.payload)

    def test_negative_commands_and_ambiguous_zones(self):
        for q in (
            "昨天跟现在的比较取消，请给今天的值",
            "对比昨天和今天的内容只是背景，请勿读取过去",
            "比较昨天和今天的工作已经取消",
            "昨天和今天都提过比较，但不允许再读历史",
            "现在和昨天的工位不做对比",
            "昨天和现在的工位有人在比较，别再读昨天的值",
            "比较昨天晚上十二点和现在",
            "昨天18:00美东时间和现在的工位分别是什么",
            "比较昨天 18:00 PST 和现在",
            "昨天 18:00+08:00 和现在分别是什么",
            "昨天下午和此刻分别是什么",
            "昨天午夜十二点和今天分别是什么",
        ):
            with self.subTest(q=q):
                self.assertNotIn(
                    "comparison", self.turn(q).read("memory_read", name="desk").payload
                )

    def test_distinguishes_negative_from_comparison_phrases(self):
        for q in ("请分别查询昨天18:30和现在的工位", "昨晚六点半和现在的工位有区别吗？"):
            with self.subTest(q=q):
                hit = self.turn(q).read("memory_read", name="desk")
                self.assertEqual(hit.payload["comparison"]["as_of"], "2024-02-29T18:30:00Z")
                self.assertEqual(hit.sources, ("base", "evening"))

    def test_explicit_refusal_rejects_model_history(self):
        t = self.turn("不用比较昨天和今天，只要现在的工位。")
        with self.assertRaises(PermissionError):
            t.read("memory_read", name="desk", as_of="2024-02-29")
        self.assertEqual(t.last_times, {})

    def test_late_report_has_two_distinct_views(self):
        self.save("reported-today", at=datetime(2024, 2, 28, tzinfo=UTC))
        for q in (
            "2024-02-29 当时已经知道的工位是什么？",
            "回到昨天零点，只按那时掌握的信息怎么选工位？",
        ):
            t = self.turn(q)
            for args in ({}, {"as_of": "2024-02-29"}, {"known_at": "2024-03-01T08:00:00Z"}):
                r = t.read("memory_read", name="desk", **args)
                self.assertEqual(r.sources, ("base",))
                self.assertEqual(
                    t.last_times, dict.fromkeys(("as_of", "known_at"), "2024-02-29T00:00:00Z")
                )
            self.assertNotIn("reported-today", str(t.final_messages("s", q)))
        for q in ("按现有资料回看2024-02-29的工位", "用今天掌握的材料回顾昨天零点的工位"):
            t = self.turn(q)
            self.assertEqual(t.read("memory_read", name="desk").sources, ("reported-today",))
            self.assertEqual(t.last_times, {"as_of": "2024-02-29T00:00:00Z"})

    def test_no_widening_of_earlier_cutoff_and_no_unvalidated_replacement(self):
        t = self.turn("截至2024-02-29，当时知道工位在哪？")
        early = "2024-02-27T05:30:00+05:30"
        t.read("memory_read", name="desk", known_at=early)
        self.assertEqual(t.last_times["known_at"], early)
        t.last_times.clear()
        self.assertEqual(t.last_times["known_at"], early)
        for v in ("bad", "2024-02-29T01:00", "2024-02-31", None):
            with self.assertRaises((ValueError, TypeError)):
                t.read("memory_read", name="desk", known_at=v)
            self.assertEqual(t.last_times, {})
        back = self.turn("按今天的信息回看2024-02-29")
        back.read("memory_read", name="desk", known_at=early)
        self.assertEqual(back.last_times["known_at"], early)

    def test_temporal_compaction_keeps_different_times_and_errors(self):
        q = "按现有资料回看2024-02-29的工位"
        t = self.turn(q)
        for day in ("2024-02-28", "2024-02-29", "2024-02-28"):
            hit = t.read("memory_read", name="desk", as_of=day)
            self.assertEqual(hit.sources, ("base",))
        final = t.final_messages("system", q)[1]["content"]
        self.assertEqual(final.count('"text":"base"'), 2)
        self.assertIn("2024-02-28T00:00:00Z", final)
        self.assertIn("2024-02-29T00:00:00Z", final)
        t = self.turn(q)
        for _ in range(2):
            t.read("memory_read", name="desk")
        with self.assertRaises(PermissionError):
            t.read("memory_read", name="private")
        final = t.final_messages("system", q)[1]["content"]
        self.assertIn("unavailable", final)
        self.assertEqual(final.count('"text":"base"'), 2)

    def test_no_knowledge_leak_when_the_user_also_specifies_output_format(self):
        self.save("late-change", at=datetime(2024, 2, 28, tzinfo=UTC))
        t = self.turn("只凭2024-02-29当时知道的信息，工位在哪？不要加解释。")
        self.assertEqual(t.read("memory_read", name="desk").sources, ("base",))

    def test_legacy_and_explicit_pair_requests(self):
        q = "现在工位在哪？昨天呢？"
        inactive = ReadTurn(self.gw, question=q)
        self.assertNotIn("comparison", inactive.read("memory_read", name="desk").payload)
        t = self.turn(q)
        self.assertEqual(t.schemas(), inactive.schemas())
        self.assertEqual(
            t.read("memory_read", name="desk", as_of="2024-02-29T18:10Z").sources, ("late",)
        )
        self.assertNotIn("comparison", t.read("memory_read", name="floor").payload)
        with self.assertRaises(PermissionError):
            t.read("memory_read", name="elsewhere")
        with self.assertRaises(PermissionError):
            t.read("memory_forget", name="desk")
        with self.assertRaises(ValueError):
            t.read("memory_read", name="desk", temporal=True)
        with self.assertRaises(ValueError):
            ReadTurn(self.gw, temporal=True, compare_days=True)
        with self.assertRaises(PermissionError):
            ReadTurn(self.gw, temporal=True, compare_key="private")
        for value in (1, "true"):
            with self.assertRaises(ValueError):
                ReadTurn(self.gw, temporal=value)

    def test_mixed_catalog_and_unbound_multi_hit_do_not_infer_times(self):
        q = "比较昨天和现在的工位"
        for more in ({}, {"tracks": {"walk": "km"}}, {"tasks": {"print": "打印"}}):
            gw = MemoryTools(self.store, "home", facts=self.gw.facts, active=True, **more)
            t = ReadTurn(gw, question=q, temporal=True)
            self.assertNotIn("comparison", t.read("memory_search", query="工位").payload)
            if more:
                self.assertEqual(t.read("memory_read", name="desk").sources, ("base",))
                self.assertNotIn("comparison", t.read("memory_read", name="desk").payload)

    def test_no_automatic_second_read_on_explicit_time_or_without_current(self):
        t = self.turn("比较昨天和现在的工位")
        self.store.forget(self.key)
        with patch.object(self.gw, "read_evidence", wraps=self.gw.read_evidence) as read:
            self.assertEqual(t.read("memory_read", name="desk").sources, ())
            self.assertEqual(read.call_count, 1)
