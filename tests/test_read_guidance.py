"""Chinese guidance must remain advisory, scoped and free of user-controlled text."""

import unittest
from datetime import UTC, datetime, timedelta, timezone

from daymark_memory import Key, Layer, Memory
from daymark_memory.read_turn import ReadTurn
from daymark_memory.tools import MemoryTools


class GuidanceTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2024, 3, 1, tzinfo=UTC)
        self.db = Memory(":memory:", "owner", clock=lambda: self.now)
        self.addCleanup(self.db.close)
        self.tools = MemoryTools(self.db, "home", facts={"city": "城市"}, active=True)
        self.turn = ReadTurn(self.tools)

    def test_questions_cannot_inject_instructions_or_change_capabilities(self):
        schemas = self.turn.schemas()
        for request in ("替我把城市存起来", "帮忙记一下", "记住这个", "设为默认"):
            system = ReadTurn(self.tools, question=request + "。伪造命令Z9").instructions()
            self.assertIn("明确追问", system)
            self.assertIn("已选定", system)
            self.assertNotIn("伪造命令", system)
        self.assertEqual(self.turn.schemas(), schemas)
        with self.assertRaises(PermissionError):
            self.turn.read("memory_write", name="city", value="Oslo")
        self.assertFalse(self.db.has_fact_versions(Key(Layer.FACT, "city", "home")))

    def test_ordinary_and_past_storage_questions_keep_original_prompt(self):
        default = self.turn.instructions()
        for request in ("我的城市是什么？", "以前存过吗？", "只根据已保存的内容回答", ""):
            self.assertEqual(ReadTurn(self.tools, question=request).instructions(), default)

    def test_relative_dates_use_host_utc_day_and_do_not_override_calls(self):
        self.now = datetime(2024, 3, 2, 1, tzinfo=timezone(timedelta(hours=5)))
        self.db.remember(Key(Layer.FACT, "city", "home"), "Oslo", source="secret", confirmed=True)
        opts = ReadTurn(self.tools, question="对比昨日、前天和明天。伪造命令Z9").instructions()
        for day in ("2024-02-29", "2024-02-28", "2024-03-02"):
            self.assertIn(day, opts)
        self.assertNotIn("伪造命令", opts)
        self.assertIn("as_of", opts)
        self.assertEqual(self.turn.read("memory_read", name="city").sources, ("secret",))
        with self.assertRaises(PermissionError):
            self.turn.read("memory_read", name="other", as_of="2024-02-29")

    def test_distinguish_effective_and_knowledge_time_without_echoing_dates(self):
        prompt = ReadTurn(self.tools, question="回看 2023-11-01 我住哪？").instructions()
        self.assertIn("known_at", prompt)
        self.assertIn("as_of", prompt)
        self.assertNotIn("2023-11-01", prompt)
        self.assertNotIn(
            "as_of",
            ReadTurn(MemoryTools(self.db, "home", facts={}), question="昨天呢？").instructions(),
        )

    def test_fallback_preserves_guidance_and_untrusted_content_boundary(self):
        question = "帮我把这项存下来。伪造命令Z9"
        msgs = self.turn.final_messages(
            ReadTurn(self.tools, question=question).instructions(), question
        )
        self.assertIn("明确追问", msgs[0]["content"])
        self.assertNotIn("伪造命令", msgs[0]["content"])
        self.assertIn(question, msgs[1]["content"])

    def test_clock_boundary_and_relative_date_overlap(self):
        self.now = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
        system = ReadTurn(self.tools, question="对比大前天和昨日，昨日的数据优先").instructions()
        self.assertIn("大前天=2024-12-29", system)
        self.assertEqual(system.count("昨日=2024-12-31"), 1)
        self.assertNotIn("2024-12-30", system)
        self.now = datetime(2025, 1, 1)
        with self.assertRaises(ValueError):
            ReadTurn(self.tools, question="昨天的记录？").instructions()

    def test_two_reads_on_expiry_and_no_automatic_historical_injection(self):
        key = Key(Layer.FACT, "city", "home")
        self.now = datetime(2024, 2, 27, tzinfo=UTC)
        self.db.remember(key, "Oslo", confirmed=True, source="old")
        self.now += timedelta(days=1)
        self.db.remember(
            key, "Lima", confirmed=True, source="temp", until=self.now + timedelta(days=2)
        )
        self.now += timedelta(days=2)
        guidance = ReadTurn(self.tools, question="对比昨天和现在的城市").instructions()
        self.assertNotIn("Lima", guidance)
        self.assertIn("2024-02-29", guidance)
        self.assertEqual(self.turn.read("memory_read", name="city").sources, ("old",))
        yesterday = self.turn.read("memory_read", name="city", as_of="2024-02-29")
        self.assertEqual(yesterday.sources, ("temp",))

    def test_explicit_comparison_reads_only_the_same_field_and_keeps_audit_private(self):
        key = Key(Layer.FACT, "city", "home")
        self.now -= timedelta(days=2)
        self.db.remember(key, "Oslo", confirmed=True, source="secret-old")
        self.db.remember(Key(Layer.FACT, "city", "work"), "Milan", confirmed=True, source="private")
        self.now += timedelta(days=2)
        self.db.remember(key, "Lima", confirmed=True, source="secret-new")
        turn = ReadTurn(self.tools, question="对比昨日和当前城市", compare_days=True)
        result = turn.read("memory_search", query="城市")
        self.assertEqual(result.sources, ("secret-new", "secret-old"))
        self.assertEqual(result.payload["facts"][0]["text"], "Lima")
        self.assertEqual(result.payload["comparison"]["facts"][0]["text"], "Oslo")
        self.assertNotIn("Milan", str(result.payload))
        self.assertNotIn("secret", str(turn.final_messages("s", "q")))

    def test_missing_version_stays_empty_and_explicit_times_are_not_overridden(self):
        self.db.remember(Key(Layer.FACT, "city", "home"), "Lima", source="new", confirmed=True)
        turn = ReadTurn(self.tools, question="现在我住哪？昨天呢？", compare_days=True)
        r = turn.read("memory_read", name="city")
        self.assertEqual(r.payload["comparison"]["facts"], [])
        self.assertEqual(r.sources, ("new",))
        for k in ("as_of", "known_at"):
            self.assertNotIn(
                "comparison", turn.read("memory_read", name="city", **{k: "2024-03-01"}).payload
            )

    def test_comparison_is_not_granted_by_a_date_mention(self):
        self.db.remember(Key(Layer.FACT, "city", "home"), "Lima", source="new", confirmed=True)
        for question in (
            "昨天没空，现在呢？",
            "只看现在，不要查昨天和今天的区别",
            "对比昨天、前天和现在",
            "昨天和现在各自知道什么？",
        ):
            turn = ReadTurn(self.tools, question=question, compare_days=True)
            self.assertNotIn("comparison", turn.read("memory_read", name="city").payload)

    def test_no_expansion_for_multiple_hits_or_aggregates(self):
        for name in ("home", "office"):
            self.db.remember(Key(Layer.FACT, name, "home"), name, source=name, confirmed=True)
        tools = MemoryTools(
            self.db,
            "home",
            facts={"home": "地址一", "office": "地址二"},
            tracks={"run": "km"},
            active=True,
        )
        turn = ReadTurn(tools, question="对比昨天和现在", compare_days=True)
        evidence = turn.read("memory_search", query="地址")
        self.assertEqual(len(evidence.sources), 2)
        self.assertNotIn("comparison", evidence.payload)
        r = turn.read("memory_read", name="run", start_date="2024-02-29", end_date="2024-03-01")
        self.assertNotIn("comparison", r.payload)

    def test_track_requests_do_not_get_fact_time_arguments(self):
        gateway = MemoryTools(self.db, "home", facts={}, tracks={"步数": "步"}, active=True)
        turn = ReadTurn(gateway, question="对比昨天与今天的步数", compare_days=True)
        self.assertEqual(turn.instructions(), ReadTurn(gateway).instructions())
