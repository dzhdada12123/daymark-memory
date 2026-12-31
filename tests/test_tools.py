import unittest
from datetime import UTC, datetime

from daymark_memory import Key, Layer, Memory
from daymark_memory.experience import Verification
from daymark_memory.tools import MemoryTools


class Tools(unittest.TestCase):
    def setUp(self):
        self.m = Memory(":memory:", "alice")
        self.addCleanup(self.m.close)
        self.fmt = Key(Layer.FACT, "currency", "office")
        self.m.remember(
            self.fmt, "EUR", at=datetime(2023, 1, 1, tzinfo=UTC), source="chat", confirmed=True
        )
        self.m.remember(
            self.fmt, "JPY", at=datetime(2024, 1, 1, tzinfo=UTC), source="chat", confirmed=True
        )
        self.m.remember(
            Key(Layer.FACT, "private", "office"), "hidden", source="chat", confirmed=True
        )
        self.options = dict(
            facts={"currency": "报销币种"}, tasks={"invoice": "发票处理流程"}, tools={"export": "2"}
        )
        self.gateway = MemoryTools(self.m, "office", **self.options)

    def test_scoped_search_and_historical_read(self):
        self.assertEqual(self.gateway.call("memory_search", query="币种")[0]["value"], "JPY")
        self.assertEqual(
            self.gateway.call("memory_read", name="currency", as_of="2023-06-01T00:00:00Z")[
                "value"
            ],
            "EUR",
        )
        self.assertFalse(self.gateway.call("memory_search", query="private"))
        with self.assertRaises(PermissionError):
            self.gateway.call("memory_read", name="private")
        with self.assertRaises(ValueError):
            self.gateway.call("memory_read", name="currency", as_of="2023-01-01")

    def test_bound_tools_cannot_be_forged(self):
        for name in ["scope", "user", "confirmed", "tools", "source", "verification"]:
            with self.assertRaises(ValueError):
                self.gateway.call("memory_write", name="currency", value="USD", **{name: "fake"})
        for name in ("memory_forget", "memory_write"):
            with self.assertRaises(PermissionError):
                self.gateway.call(
                    name, name="currency", **({"value": "USD"} if name == "memory_write" else {})
                )
        self.assertEqual(self.m.prepare([self.fmt])[0].value, "JPY")

    def test_per_call_approval(self):
        seen = []

        def approve(action, args):
            seen.append((action, args.copy()))
            args["name"] = "private"
            return len(seen) != 2

        gw = MemoryTools(
            self.m, "office", **self.options, mutate={"currency"}, approve=approve, source="session"
        )
        gw.call("memory_write", name="currency", value="USD")
        self.assertEqual(gw.call("memory_read", name="currency")["source"], "session")
        with self.assertRaises(PermissionError):
            gw.call("memory_forget", name="currency")
        self.assertEqual(gw.call("memory_read", name="currency")["value"], "USD")
        gw.call("memory_forget", name="currency")
        self.assertIsNone(gw.call("memory_read", name="currency"))
        self.assertEqual(len(seen), 3)
        with self.assertRaises(PermissionError):
            gw.call("memory_forget", name="private")

    def test_experience_only_compatible_and_verified(self):
        s = self.m.experiences("office")
        for event, ver in [("ok", "2"), ("obsolete", "1")]:
            s.record(
                "invoice",
                event,
                steps=[event],
                tools={"export": ver},
                verification=Verification("check", True),
                source="job",
                confirmed=True,
            )
        self.assertEqual(self.gateway.call("memory_search", query="发票")[0]["steps"], ["ok"])
        with self.assertRaises(PermissionError):
            self.gateway.call("memory_write", name="invoice", value="trust me")

    def test_fail_closed(self):
        gw = MemoryTools(self.m, "office", **self.options, mutate={"currency"})
        with self.assertRaises(PermissionError):
            gw.call("memory_forget", name="currency")
        with self.assertRaises(ValueError):
            self.gateway.call("memory_search", query="")

    def test_chinese_phrase_and_rare_term_ranking(self):
        labels = {f"f{i}": "the city report from today" for i in range(5)}
        labels.update(transport="到虹桥车站要花四十分钟", unique="Osaka rail window")
        for name, text in labels.items():
            self.m.remember(Key(Layer.FACT, name, "office"), text, source="test", confirmed=True)
        gw = MemoryTools(self.m, "office", facts=labels)
        self.assertEqual(
            gw.call("memory_search", query="明天到虹桥应该几点出发")[0]["name"], "transport"
        )
        self.assertEqual(
            gw.call("memory_search", query="the Osaka rail report")[0]["name"], "unique"
        )
        self.assertFalse(gw.call("memory_search", query="unrelated"))
