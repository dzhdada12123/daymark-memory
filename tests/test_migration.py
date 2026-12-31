"""The legacy fixture is built without invoking the SDK under test."""

import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from daymark_memory import Key, Layer, Memory

LEGACY = """CREATE TABLE versions(
    owner TEXT, layer TEXT, scope TEXT, name TEXT, since TEXT,
    value TEXT NOT NULL, source TEXT NOT NULL,
    PRIMARY KEY(owner,layer,scope,name,since))"""


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "memory.db"
        self.key = Key(Layer.FACT, "city")
        db = sqlite3.connect(self.path)
        with db:
            db.execute(LEGACY)
            for user, city in (("alice", "北京"), ("bob", "上海")):
                db.execute(
                    "INSERT INTO versions VALUES(?,?,?,?,?,?,?)",
                    (user, "fact", "", "city", "2025-02-01T00:00:00.000000+00:00", city, "legacy"),
                )
        db.close()

    def open(self, user="alice"):
        m = Memory(self.path, user)
        self.addCleanup(m.close)
        return m

    def test_legacy_values_survive_reopen(self):
        for user, city in (("alice", "北京"), ("bob", "上海"), ("alice", "北京")):
            m = self.open(user)
            (item,) = m.prepare([self.key])
            self.assertEqual((item.value, item.source), (city, "legacy"))
            m.close()

    def test_schema_and_unknown_record_time(self):
        m = self.open()
        self.assertEqual(m.db.execute("PRAGMA user_version").fetchone(), (2,))
        row = m.db.execute("SELECT id,recorded_at FROM revisions WHERE owner='alice'").fetchone()
        self.assertIsNone(row[1])
        m.close()
        m = self.open()
        self.assertEqual(
            m.db.execute("SELECT id FROM revisions WHERE owner='alice'").fetchone(), row[:1]
        )
        with self.assertRaises(sqlite3.OperationalError):
            m.db.execute("DELETE FROM versions")

    def test_interrupt_before_version_stamp_rolls_back(self):
        from daymark_memory.schema import initialize

        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)

        def deny_stamp(action, name, value, *args):
            if action == sqlite3.SQLITE_PRAGMA and name == "user_version" and value:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(deny_stamp)
        with self.assertRaises(sqlite3.DatabaseError):
            initialize(db)
        db.set_authorizer(None)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (0,))
        self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone(), (2,))
        self.assertIsNone(
            db.execute("SELECT name FROM sqlite_master WHERE name='revisions'").fetchone()
        )
        self.assertEqual(self.open().prepare([self.key])[0].value, "北京")

    def test_refuse_future_schema(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.execute("PRAGMA user_version=3")
        with self.assertRaises(ValueError):
            self.open()
        self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone(), (2,))

    def test_reject_unrelated_database(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.execute("ALTER TABLE versions RENAME TO unrelated")
        with self.assertRaises(ValueError):
            self.open()
        self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (0,))

    def test_legacy_does_not_invent_knowledge(self):
        from datetime import UTC, datetime

        m = self.open()
        when = datetime(2025, 3, 1, tzinfo=UTC)
        (row,) = m.prepare([self.key], as_of=when)
        self.assertIsNone(row.recorded_at)
        self.assertFalse(m.prepare([self.key], as_of=when, known_at=when))
        m.remember(
            self.key, "杭州", source="chat", confirmed=True, at=when, replaces=row.revision_id
        )
        self.assertEqual(m.prepare([self.key], as_of=when)[0].value, "杭州")

    def test_backup_upgrade_and_restore(self):
        original = sqlite3.connect(self.path)
        self.addCleanup(original.close)
        backup = sqlite3.connect(self.path.with_suffix(".backup"))
        self.addCleanup(backup.close)
        original.backup(backup)
        self.assertEqual(backup.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        m = self.open()
        self.assertEqual(m.db.execute("PRAGMA user_version").fetchone(), (2,))
        m.close()
        restored = sqlite3.connect(self.path.with_suffix(".restored"))
        self.addCleanup(restored.close)
        backup.backup(restored)
        self.assertEqual(restored.execute("PRAGMA user_version").fetchone(), (0,))
        self.assertEqual(
            restored.execute("SELECT value FROM versions ORDER BY owner").fetchall(),
            [("北京",), ("上海",)],
        )

    def test_cross_user_revision_ids_do_not_authorize_writes(self):
        a = self.open()
        b = self.open("bob")
        fact = a.prepare([self.key])[0].revision_id
        with self.assertRaises(ValueError):
            b.remember(self.key, "成都", source="chat", confirmed=True, replaces=fact)
        from datetime import UTC, datetime

        plan = a.plan(
            self.key, "杭州", at=datetime(2028, 1, 1, tzinfo=UTC), source="chat", confirmed=True
        )
        with self.assertRaises(ValueError):
            b.cancel_plan(self.key, plan, source="chat", confirmed=True)
        self.assertFalse(b.plans(self.key))
        self.assertEqual(b.forget(self.key), 1)
        self.assertEqual(a.plans(self.key)[0].revision_id, plan)
        self.assertEqual(a.prepare([self.key])[0].revision_id, fact)

    def test_temporal_store_upgrade_and_interrupt(self):
        from daymark_memory.schema import initialize

        m = self.open()
        db = m.db
        before = db.execute("SELECT * FROM revisions ORDER BY id").fetchall()
        db.execute("DROP TABLE experiences")
        db.execute("PRAGMA user_version=1")

        def deny_stamp(action, name, value, *args):
            if action == sqlite3.SQLITE_PRAGMA and name == "user_version" and value:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(deny_stamp)
        with self.assertRaises(sqlite3.DatabaseError):
            initialize(db)
        db.set_authorizer(None)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
        self.assertIsNone(
            db.execute("SELECT name FROM sqlite_master WHERE name='experiences'").fetchone()
        )
        initialize(db)
        self.assertEqual(db.execute("SELECT * FROM revisions ORDER BY id").fetchall(), before)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))
        self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone(), (1,))
        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
