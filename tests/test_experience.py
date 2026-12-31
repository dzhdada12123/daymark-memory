import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from daymark_memory import Key, Layer, Memory
from daymark_memory.experience import Verification


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "invoices.csv"
        self.now = datetime(2026, 1, 1, tzinfo=UTC)
        self.m = Memory(self.path.with_suffix(".db"), "alice", clock=lambda: self.now)
        self.addCleanup(self.m.close)
        self.store = self.m.experiences("office")

    def verify(self):
        if not self.path.is_file():
            return Verification("invoice-check-v1", False, "missing file")
        if self.path.read_text() != "id,total\nA,42\n":
            return Verification("invoice-check-v1", False, "wrong total")
        return Verification("invoice-check-v1", True)

    def record(self, **kw):
        args = dict(
            steps=["read", "group", "export"],
            tools={"export": "1"},
            source="run-1",
            verification=self.verify(),
            confirmed=True,
        )
        args.update(kw)
        return self.store.record("invoice", "a", **args)

    def test_e1_verified_artifact_and_persistence(self):
        self.path.write_text("id,total\nA,42\n")
        self.assertTrue(self.record())
        second = Memory(self.path.with_suffix(".db"), "alice")
        self.addCleanup(second.close)
        (event,) = second.experiences("office").history("invoice")
        self.assertEqual(event.steps, ("read", "group", "export"))
        self.assertEqual(event.tools, {"export": "1"})
        self.assertEqual(
            (event.outcome, event.source, event.verification.source),
            ("success", "run-1", "invoice-check-v1"),
        )
        self.assertEqual(self.store.stats("invoice").successes, 1)

    def test_e2_retry_and_conflict(self):
        self.path.write_text("id,total\nA,420\n")
        self.assertTrue(self.record())
        self.now = self.now.replace(day=2)
        self.assertFalse(self.record())
        with self.assertRaises(ValueError):
            self.record(source="different")
        self.assertEqual(self.store.stats("invoice").attempts, 1)
        self.assertEqual(self.store.stats("invoice").successes, 0)
        self.assertEqual(self.store.history("invoice")[0].verification.reason, "wrong total")

    def test_e3_correction_is_not_a_success(self):
        self.record(verification=None)
        args = dict(source="chat-1", confirmed=True)
        self.assertTrue(self.store.correct("invoice", "b", "a", "按部门分组", **args))
        self.assertFalse(self.store.correct("invoice", "b", "a", "按部门分组", **args))
        self.assertEqual(self.store.stats("invoice").attempts, 1)
        self.assertEqual(self.store.stats("invoice").successes, 0)
        correction = next(e for e in self.store.history("invoice") if e.corrects)
        self.assertEqual((correction.correction, correction.source), ("按部门分组", "chat-1"))
        with self.assertRaises(ValueError):
            self.store.correct("invoice", "c", "b", "bad target", **args)

    def test_e4_tool_success_missing_output(self):
        self.record(steps=["tool reported success"])
        (event,) = self.store.history("invoice")
        self.assertEqual(event.outcome, "failure")
        self.assertEqual(event.verification.reason, "missing file")
        self.assertEqual(self.store.stats("invoice").failures, 1)

    def test_untrusted_input_and_unverified_attempt(self):
        self.assertFalse(self.record(confirmed=False))
        for bad in (True, "success", {"passed": True}):
            with self.assertRaises(ValueError):
                self.record(verification=bad)
        with self.assertRaises(ValueError):
            Verification("check", False)
        self.record(verification=None)
        self.assertEqual(self.store.stats("invoice").unverified, 1)
        self.assertEqual(self.store.stats("invoice").successes, 0)
        self.assertEqual(self.store.forget("invoice"), 1)
        self.assertFalse(self.store.history("invoice"))

    def test_preference_scope_and_forget_cascade(self):
        key = Key(Layer.FACT, "format", "office")
        self.m.remember(key, "csv", source="chat", confirmed=True)
        (pref,) = self.m.prepare([key])
        with self.assertRaises(ValueError):
            self.m.experiences("home").record(
                "invoice",
                "a",
                steps=["read"],
                tools={},
                source="run",
                preference=pref,
                confirmed=True,
            )
        self.record(preference=pref)
        self.store.correct("invoice", "b", "a", "按部门分组", source="chat", confirmed=True)
        self.m.forget(key)
        self.assertFalse(self.store.history("invoice"))

    def test_forget_counts_corrections_and_rejects_invalid_time(self):
        with self.assertRaises(ValueError):
            self.record(at=self.now.replace(day=2))
        with self.assertRaises(ValueError):
            self.record(until=self.now)
        self.record()
        self.store.correct("invoice", "b", "a", "retry", source="chat", confirmed=True)
        self.assertEqual(self.store.forget("invoice"), 2)
        self.assertFalse(self.store.history("invoice"))
