import unittest

from daymark_memory import Key, Layer, Memory
from daymark_memory.tools import MemoryTools


class HybridTests(unittest.TestCase):
    def setUp(self):
        self.m = Memory(":memory:", "a")
        self.addCleanup(self.m.close)
        self.labels = {"train": "二等座", "bill": "报销币种"}
        for k in (*self.labels, "secret"):
            self.m.remember(Key(Layer.FACT, k, "trip"), k, confirmed=True, source=k)

    def gateway(self, encoder):
        return MemoryTools(self.m, "trip", facts=self.labels, encoder=encoder)

    def test_implicit_preference(self):
        seen = []

        def encoder(texts):
            seen.extend(texts)
            return [[1, 0] if x in ("火车出行", "二等座") else [0, 1] for x in texts]

        gw = self.gateway(encoder)
        self.assertEqual(gw.call("memory_search", query="火车出行")[0]["value"], "train")
        self.assertNotIn("secret", seen)
        self.m.forget(Key(Layer.FACT, "train", "trip"))
        seen.clear()
        self.assertEqual(gw.call("memory_search", query="火车出行"), [])
        self.assertNotIn("二等座", seen)

    def test_broken_encoders_fall_back_to_keywords(self):
        for result in ([], [[0, 0]] * 3, [[float("nan")]] * 3, [[1], [1, 2], [1]], None):
            gw = self.gateway(lambda texts, result=result: result)
            self.assertEqual(gw.call("memory_search", query="报销")[0]["name"], "bill")
            self.assertEqual(gw.last_search_mode, "fallback")

        def fail(texts):
            raise RuntimeError("backend unavailable")

        self.assertEqual(self.gateway(fail).call("memory_search", query="报销")[0]["name"], "bill")

    def test_low_similarity_and_unchanged_default(self):
        for encoder in (None, lambda texts: [[1, 0], [0, 1], [0, 1]]):
            gw = self.gateway(encoder)
            self.assertEqual(gw.call("memory_search", query="meeting"), [])
            self.assertEqual(gw.call("memory_search", query="二等座")[0]["name"], "train")

    def test_no_model_override_and_bounded(self):
        for i in range(6):
            k = f"x{i}"
            self.labels[k] = "座位"
            self.m.remember(Key(Layer.FACT, k, "trip"), k, confirmed=True, source=k)
        gw = self.gateway(lambda texts: [[1, 0]] * len(texts))
        with self.assertRaises(ValueError):
            gw.call("memory_search", query="seat", encoder=True)
        hits = gw.call("memory_search", query="座位")
        self.assertEqual(len({x["name"] for x in hits}), 3)
        self.assertEqual(gw.last_search_mode, "hybrid")


class ActiveSearch(unittest.TestCase):
    def setUp(self):
        self.m = Memory(":memory:", "a")
        self.addCleanup(self.m.close)
        self.labels = {"station": "虹桥通勤", "buffer": "提前进站"}
        for k in self.labels:
            self.m.remember(Key(Layer.FACT, k, "trip"), k, confirmed=True, source=k)

    def test_focus_is_opt_in(self):
        from daymark_memory.tools import schema

        gw = MemoryTools(self.m, "trip", facts=self.labels)
        self.assertNotIn("focus", schema("memory_search")["parameters"]["properties"])
        with self.assertRaises(ValueError):
            gw.call("memory_search", query="虹桥", focus="进站")
        with self.assertRaises(ValueError):
            gw.call("memory_read", name="buffer", focus="进站")

    def test_focus_search(self):
        gw = MemoryTools(self.m, "trip", facts=self.labels, active=True)
        self.assertIn("focus", gw.schema("memory_search")["parameters"]["properties"])
        self.assertNotIn("focus", gw.schema("memory_write")["parameters"]["properties"])
        for x in [None, "", [], "x" * 97]:
            with self.assertRaises(ValueError):
                gw.call("memory_search", query="虹桥", focus=x)
        hits = gw.call("memory_search", query="虹桥", focus="进站提前")
        self.assertEqual([x["name"] for x in hits], ["station", "buffer"])
        self.assertEqual(len(gw.call("memory_search", query="虹桥", focus="虹桥")), 1)

    def test_active_read_description(self):
        gw = MemoryTools(self.m, "trip", facts=self.labels, active=True)
        for key in ("as_of", "known_at"):
            self.assertIn(key, gw.schema("memory_read")["description"])

    def test_search_uses_historical_knowledge_and_validity(self):
        from datetime import UTC, datetime

        now = datetime(2025, 1, 1, tzinfo=UTC)
        m = Memory(":memory:", "a", clock=lambda: now)
        self.addCleanup(m.close)
        key = Key(Layer.FACT, "city", "home")
        m.remember(key, "A", source="s1", confirmed=True)
        now = datetime(2025, 3, 15, tzinfo=UTC)
        m.remember(key, "B", at=now.replace(day=1), source="s2", confirmed=True)
        prior = m.prepare([key])[0]
        now = now.replace(day=18)
        m.remember(
            key, "B", at=now.replace(day=5), source="s3", replaces=prior.revision_id, confirmed=True
        )
        gw = MemoryTools(m, "home", facts={"city": "寄件城市"}, active=True)
        at = dict(as_of="2025-03-03T00:00:00Z")
        self.assertEqual(gw.call("memory_search", query="寄件")[0]["source"], "s3")
        self.assertEqual(gw.call("memory_search", query="寄件", **at)[0]["source"], "s1")
        self.assertEqual(
            gw.call("memory_search", query="寄件", known_at="2025-03-16T00:00:00Z", **at)[0][
                "source"
            ],
            "s2",
        )
        with self.assertRaises(ValueError):
            gw.call("memory_search", query="寄件", as_of="2025-03-05")
        m.forget(key)
        self.assertEqual(gw.call("memory_search", query="寄件", **at), [])
