"""SDK boundaries for both native host adapters. All stores are temporary."""

import io
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from daymark_memory import Key, Layer, Memory
from daymark_memory.connectors import deployment
from daymark_memory.daymark import main


class ConnectorTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "test space"
        self.home = self.root / "my ledger"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HERMES_HOME": str(self.root / "hermes"),
                    "OPENCLAW_STATE_DIR": str(self.root / "openclaw"),
                },
            )
        )

    def cli(self, *args, data="", ok=True):
        p = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "daymark_memory.daymark",
                "--home",
                str(self.home),
                *args,
            ],
            input=data,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(p.returncode == 0, ok, (p.stdout, p.stderr))
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def invoke(self, tool, **args):
        return json.loads(self.cli("invoke", "daymark_" + tool, data=json.dumps(args)))

    def test_confirmed_revisions_temporal_catalog_and_deletion(self):
        self.cli("remember", "city", data="unapproved", ok=False)
        self.cli("remember", "city", "--c", data="unapproved", ok=False)
        self.assertFalse(self.home.exists())
        self.cli("remember", "city", "--confirm", "--at", "2024-01-01T00:00Z", data="住在北京")
        self.cli("remember", "city", "--confirm", "--at", "2025-01-01T00:00Z", data="住在上海")
        self.assertEqual(self.invoke("read", name="city")["text"], "住在上海")
        past = "2024-06-01T00:00Z"
        self.assertEqual(self.invoke("search", query="北京", as_of=past)[0]["text"], "住在北京")
        self.assertEqual(self.invoke("search", query="上海", as_of=past), [])
        self.assertIsNone(self.invoke("read", name="city", known_at=past))
        self.cli("forget", "city", ok=False)
        self.cli("forget", "city", "--c", ok=False)
        self.assertTrue(self.invoke("search", query="上海"))
        self.cli("forget", "city", "--confirm")
        self.assertIsNone(self.invoke("read", name="city", as_of=past))
        self.assertEqual(self.invoke("search", query="北京"), [])

    def test_model_cannot_mutate_change_scope_or_supply_malformed_args(self):
        self.cli("remember", "safe", "--confirm", data="train")
        for args in [
            {"user": "bob"},
            {"scope": "other"},
            {"source": "fake"},
            {"offset": True},
            {"offset": -1},
            {"name": 1},
            {"name": "  "},
            {"as_of": "2020-01-01"},
            {"home": "../"},
        ]:
            result = self.invoke("read", **({"name": "safe"} | args))
            self.assertIn("error", result)
            self.assertNotIn(str(self.root), str(result))
        for payload in [
            "null",
            "{}",
            "{",
            '{"query":true}',
            '["test"]',
            '{"query":"   "}',
            "x" * 65537,
        ]:
            self.assertIn("error", json.loads(self.cli("invoke", "daymark_search", data=payload)))
        self.cli("invoke", "daymark_forget", data='{"name":"safe"}', ok=False)
        self.assertEqual(self.invoke("read", name="safe")["text"], "train")

    def test_shortlist_and_excerpt_of_relevant_turn(self):
        for i in range(4):
            self.cli("remember", f"trip{i}", "--confirm", data="user: train reservations")
        self.assertEqual(len(self.invoke("search", query="train")), 3)
        long = "user: trip\nassistant: " + "A" * 4000 + "\nuser: bicycle\nassistant: " + "B" * 4000
        self.cli("remember", "itinerary", "--confirm", data=long)
        (hit,) = self.invoke("search", query="bicycle")
        self.assertIn("bicycle", hit["text"])
        self.assertLessEqual(len(hit["text"]), 6000)

    def test_paged_long_turn_read(self):
        text = (
            "user: train\n"
            + "assistant: text\n" * 400
            + "user: bicycle\n"
            + "assistant: ok\n" * 350
        )
        self.cli("remember", "trip", "--confirm", data=text)
        (hit,) = self.invoke("search", query="bicycle")
        # A dense transcript can use the entire excerpt budget on edge turns.
        mid = self.invoke("read", name=hit["name"], offset=hit["read_offset"])
        self.assertIn("bicycle", mid["text"])
        self.assertLessEqual(len(hit["text"]), 6000)
        self.assertEqual(hit["length"], len(text))
        result = ""
        while len(result) < len(text):
            page = self.invoke("read", name="trip", offset=len(result))
            self.assertTrue(0 < len(page["text"]) <= 6000)
            result += page["text"]
        self.assertEqual(result, text)
        self.assertEqual(self.invoke("read", name="trip", offset=len(text))["text"], "")

    def test_read_only_open_never_initializes_or_migrates(self):
        self.root.mkdir()
        src = self.root / "uninitialized.db"
        with self.assertRaises(sqlite3.OperationalError):
            Memory(src, "owner", read_only=True)
        self.assertFalse(src.exists())
        src.touch()
        with self.assertRaises(ValueError):
            Memory(src, "owner", read_only=True)
        self.assertEqual(src.read_bytes(), b"")

    def test_existing_sdk_database_is_read_only_and_allowlisted(self):
        self.root.mkdir()
        db = self.root / "data #1.sqlite3"
        for user, scope, value in [
            ("alice", "work", "train"),
            ("alice", "home", "car"),
            ("bob", "work", "bus"),
        ]:
            with closing(Memory(db, user)) as m:
                m.remember(Key(Layer.FACT, "trip", scope), value, source="private", confirmed=True)
                m.remember(
                    Key(Layer.FACT, "secret", scope),
                    "train secret",
                    source="private",
                    confirmed=True,
                )
        before = db.read_bytes()
        args = (
            "bind",
            "--database",
            str(db),
            "--user",
            "alice",
            "--scope",
            "work",
            "--allow",
            "trip",
        )
        self.cli(*args)
        self.cli(*args, ok=False)
        self.assertIsNone(self.invoke("read", name="secret"))
        (hit,) = self.invoke("search", query="train")
        self.assertEqual(hit["text"], "train")
        self.assertNotIn("private", str(hit))
        self.cli("forget", "trip", "--confirm", ok=False)
        self.cli("remember", "trip", "--confirm", data="foo", ok=False)
        with closing(Memory(db, "alice", read_only=True)) as m:
            with self.assertRaises(sqlite3.OperationalError):
                m.forget(Key(Layer.FACT, "trip", "work"))
        self.assertEqual(db.read_bytes(), before)
        db.unlink()
        self.assertIn("error", self.invoke("read", name="trip"))
        self.assertFalse(db.exists())

    def test_both_repeat_conflict_and_detach_preserve_data(self):
        with (
            patch.object(deployment, "probe"),
            patch("sys.stdout", io.StringIO()),
            patch("sys.stderr", io.StringIO()),
        ):

            def run(*args):
                return main(["--home", str(self.home), *args])

            self.assertEqual(run("connect", "both"), 0)
            self.assertEqual(run("connect", "both"), 0)
            self.assertEqual(run("doctor", "both"), 0)
            self.cli("remember", "city", "--confirm", data="Paris")
            dirs = [
                self.root / "hermes/plugins/daymark-ledger",
                self.root / "openclaw/extensions/daymark-ledger",
            ]
            self.assertEqual(
                (dirs[0] / "daymark.json").read_bytes(), (dirs[1] / "daymark.json").read_bytes()
            )
            notice = Path(deployment.__file__).with_name("LICENSE").read_bytes()
            self.assertIn(b"MIT License", notice)
            for folder in dirs:
                self.assertEqual((folder / "LICENSE").read_bytes(), notice)
            modified = dirs[1] / "index.cjs"
            old = modified.read_bytes()
            modified.write_text("custom")
            for cmd in ["connect", "doctor", "disconnect"]:
                self.assertNotEqual(run(cmd, "both"), 0)
            self.assertEqual(modified.read_text(), "custom")
            self.assertTrue((dirs[0] / "plugin.yaml").exists())
            modified.write_bytes(old)
            self.assertEqual(run("disconnect", "both"), 0)
            self.assertFalse(any(d.exists() for d in dirs))
            self.assertEqual(self.invoke("read", name="city")["text"], "Paris")
