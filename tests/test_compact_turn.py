"""Opt-in single-batch answering must retain evidence and fail open to more reads."""

import json
import unittest
from datetime import UTC, datetime

from daymark_memory import Key, Layer, Memory
from daymark_memory.read_turn import ReadTurn
from daymark_memory.tools import MemoryTools


class CompactTurnTests(unittest.TestCase):
    def setUp(self):
        self.db = Memory(":memory:", "alice", clock=lambda: datetime(2025, 1, 2, tzinfo=UTC))
        self.addCleanup(self.db.close)
        self.db.remember(Key(Layer.FACT, "a", "home"), "甲", confirmed=True, source="secret")
        self.gw = MemoryTools(self.db, "home", facts={"a": "字段", "b": "空白"}, active=True)

    def test_duplicate_results_keep_audit_outside_two_message_answer(self):
        turn = ReadTurn(self.gw)
        for _ in range(2):
            self.assertEqual(turn.read("memory_read", name="a").sources, ("secret",))
        msgs = turn.try_final_messages("system", "提问")
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])
        self.assertEqual(str(msgs).count("甲"), 1)
        self.assertNotIn("secret", str(msgs))
        self.assertNotIn("提问", msgs[0]["content"])
        self.assertIn("提问", msgs[1]["content"])
        with self.assertRaises(RuntimeError):
            turn.read("memory_read", name="a")
        with self.assertRaises(RuntimeError):
            turn.try_final_messages("s", "q")

    def test_keep_equal_values_at_distinct_times(self):
        turn = ReadTurn(self.gw)
        for args in ({}, {"as_of": "2025-01-02"}, {"known_at": "2025-01-02"}):
            turn.read("memory_read", name="a", **args)
        self.assertIsNone(turn.try_final_messages("s", "q"))
        text = turn.final_messages("s", "q")[1]["content"]
        self.assertEqual(text.count("甲"), 3)
        self.assertIn("known_at", text)
        self.assertIn("as_of", text)

    def test_no_empty_failed_or_partial_batch(self):
        for name in ("b", "denied"):
            turn = ReadTurn(self.gw)
            self.assertIsNone(turn.try_final_messages("s", "q"))
            turn.read("memory_read", name="a")
            if name == "denied":
                with self.assertRaises(PermissionError):
                    turn.read("memory_read", name=name)
            else:
                turn.read("memory_read", name=name)
            self.assertIsNone(turn.try_final_messages("s", "q"))
            self.assertEqual(turn.read("memory_read", name="a").sources, ("secret",))
            self.assertIn("甲", str(turn.final_messages("s", "q")))

    def test_track_or_missing_procedure_needs_followup(self):
        for extra in (dict(tracks={"散步": "步"}), dict(tasks={"export": "导出"})):
            turn = ReadTurn(MemoryTools(self.db, "home", facts={"a": "字段"}, **extra))
            turn.read("memory_read", name="a")
            self.assertIsNone(turn.try_final_messages("s", "q"))

    def test_no_eligible_procedure_is_evidence(self):
        turn = ReadTurn(MemoryTools(self.db, "home", facts={}, tasks={"export": "导出"}))
        turn.read("memory_read", name="export")
        self.assertIn('"eligible":[]', turn.try_final_messages("s", "q")[1]["content"])

    def test_missing_comparison_is_not_sufficient(self):
        turn = ReadTurn(self.gw, question="比较昨天和现在", compare_days=True)
        turn.read("memory_read", name="a")
        self.assertIsNone(turn.try_final_messages("s", "q"))

    def test_standard_final_preserves_duplicate_payloads(self):
        turn = ReadTurn(self.gw)
        for _ in range(2):
            turn.read("memory_read", name="a")
        self.assertEqual(
            json.dumps(turn.final_messages("s", "q"), ensure_ascii=False).count("甲"), 2
        )

    def test_automatic_midnight_result_does_not_settle_an_intraday_question(self):
        self.db.remember(
            Key(Layer.FACT, "a", "home"),
            "乙",
            source="old",
            confirmed=True,
            at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        turn = ReadTurn(self.gw, question="对比昨天18:00和现在", compare_days=True)
        value = turn.read("memory_read", name="a")
        self.assertTrue(value.payload["comparison"]["facts"])
        self.assertIsNone(turn.try_final_messages("s", "q"))

    def test_expired_override_requires_followup_even_when_current_value_is_unique(self):
        self.db.remember(
            Key(Layer.FACT, "a", "home"),
            "过去",
            source="earlier",
            at=datetime(2024, 12, 31, tzinfo=UTC),
            until=datetime(2025, 1, 1, tzinfo=UTC),
            confirmed=True,
        )
        turn = ReadTurn(self.gw)
        self.assertEqual(turn.read("memory_read", name="a").sources, ("secret",))
        self.assertIsNone(turn.try_final_messages("s", "q"))
        self.assertEqual(
            turn.read("memory_read", name="a", as_of="2024-12-31").sources, ("earlier",)
        )

    def test_other_scope_versions_do_not_affect_routing(self):
        for n in (1, 2):
            self.db.remember(
                Key(Layer.FACT, "a", "work"),
                "隔离",
                source="private",
                at=datetime(2024, 12, n, tzinfo=UTC),
                confirmed=True,
            )
        turn = ReadTurn(self.gw)
        turn.read("memory_read", name="a")
        answer = turn.try_final_messages("s", "q")
        self.assertIsNotNone(answer)
        self.assertNotIn("隔离", str(answer))

    def test_advice_is_not_a_single_lookup(self):
        for question in ("替我记住这个选择", "如果以后说记一下，今天也仅需列举", "回看之前的选择"):
            turn = ReadTurn(self.gw, question=question)
            turn.read("memory_read", name="a")
            self.assertIsNone(turn.try_final_messages("s", question))

    def test_forgotten_field_does_not_trigger_fast_answer(self):
        turn = ReadTurn(self.gw)
        turn.read("memory_read", name="a")
        self.db.forget(Key(Layer.FACT, "a", "home"))
        self.assertIsNone(turn.try_final_messages("s", "q"))

    def test_positive_workflow_keeps_normal_answer_context(self):
        from daymark_memory.experience import Verification

        gw = MemoryTools(self.db, "home", facts={}, tasks={"export": "导出"}, tools={"csv": "1"})
        gw.store.record(
            "export",
            "run",
            steps=["导出"],
            tools={"csv": "1"},
            source="log",
            verification=Verification("accepted", True),
            confirmed=True,
        )
        turn = ReadTurn(gw)
        result = turn.read("memory_read", name="export")
        self.assertTrue(result.payload["procedures"][0]["eligible"])
        self.assertIsNone(turn.try_final_messages("s", "q"))
        self.assertIn("导出", str(turn.final_messages("s", "q")))
