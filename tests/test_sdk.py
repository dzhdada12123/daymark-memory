import unittest
from datetime import UTC, datetime

from daymark_memory import Key, Layer, Memory


class SDK(unittest.TestCase):
    def setUp(self):
        self.m = Memory(":memory:", "alice")
        self.addCleanup(self.m.close)
        self.k = Key(Layer.FACT, "city")
        self.t = datetime(2025, 1, 1, tzinfo=UTC)

    def write(self, k, v, **kw):
        return self.m.remember(k, v, source="chat", confirmed=True, **kw)

    def test_history(self):
        self.write(self.k, "杭州")
        self.write(self.k, "北京", at=self.t)
        self.assertFalse(self.m.remember(self.k, "上海", source="proposal"))
        self.assertEqual(self.m.prepare([self.k])[0].value, "杭州")
        self.assertEqual(self.m.prepare([self.k], as_of=self.t)[0].value, "北京")
        self.assertEqual(self.m.forget(self.k), 2)
        self.assertFalse(self.m.prepare([self.k], as_of=self.t))

    def test_route(self):
        keys = [Key(layer, "report", "job") for layer in Layer]
        for key in keys:
            self.write(key, "MD")
        self.assertFalse(self.m.prepare([]))
        self.assertEqual(len(self.m.prepare(keys * 2)), 5)
        self.assertEqual(len(self.m.prepare(keys, max_chars=3)), 1)
        self.assertEqual(self.m.finish("job"), 1)
        self.assertEqual(len(self.m.prepare(keys)), 4)
        self.assertFalse(self.m.prepare([Key(Layer.CORE, "report", "other")]))

    def test_users(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            a, b = [Memory(tmp + "/db", u) for u in ("a", "b")]
            try:
                a.remember(self.k, "杭州", source="chat", confirmed=True)
                self.assertEqual(b.forget(self.k), 0)
                self.assertFalse(b.prepare([self.k]))
                self.assertEqual(a.prepare([self.k])[0].source, "chat")
            finally:
                a.close()
                b.close()
