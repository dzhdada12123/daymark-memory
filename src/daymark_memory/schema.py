"""Atomic schema upgrades for facts and experience."""

import sqlite3

VERSION = 2
LEGACY_COLUMNS = ("owner", "layer", "scope", "name", "since", "value", "source")


def initialize(db: sqlite3.Connection) -> None:
    """Upgrade a dedicated store in one transaction, including the version stamp."""
    # SQLite ignores changes to foreign_keys inside an active transaction.
    db.execute("PRAGMA foreign_keys=ON")
    with db:
        db.execute("BEGIN IMMEDIATE")
        (version,) = db.execute("PRAGMA user_version").fetchone()
        if version not in (0, 1, VERSION):
            raise ValueError(f"Unsupported memory schema {version}")
        if version == 0:
            _temporal(db)
        db.execute("SELECT id, recorded_at, closed_at FROM revisions LIMIT 0")
        if version < 2:
            _experience(db)
            db.execute(f"PRAGMA user_version={VERSION}")
        db.execute("SELECT event_id, task, payload FROM experiences LIMIT 0")


def _experience(db):
    """Schema 2 links attempts to preferences and corrections to their attempts."""
    # The composite self-reference keeps each correction in its target task.
    db.execute("""CREATE TABLE experiences(
        owner TEXT NOT NULL, scope TEXT NOT NULL, task TEXT NOT NULL, event_id TEXT NOT NULL,
        recorded_at TEXT NOT NULL, occurred_at TEXT NOT NULL, payload TEXT NOT NULL,
        preference_id TEXT REFERENCES revisions(id) ON DELETE CASCADE,
        corrects TEXT,
        PRIMARY KEY(owner,scope,task,event_id),
        FOREIGN KEY(owner,scope,task,corrects)
          REFERENCES experiences(owner,scope,task,event_id) ON DELETE CASCADE
    )""")
    db.execute("CREATE INDEX preference_refs ON experiences(preference_id)")
    db.execute("CREATE INDEX correction_refs ON experiences(owner,scope,task,corrects)")


def _temporal(db):
    """Build the temporal tables on a new database or a recognized legacy store."""
    tables = {
        name
        for (name,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    if tables:
        info = db.execute("PRAGMA table_info(versions)").fetchall()
        if (
            tables != {"versions"}
            or tuple(r[1] for r in info) != LEGACY_COLUMNS
            or [r[5] for r in info] != [1, 2, 3, 4, 5, 0, 0]
        ):
            raise ValueError("Unrecognized legacy store")

    db.execute("""CREATE TABLE revisions(
        id TEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(16)))),
        owner TEXT NOT NULL, layer TEXT NOT NULL, scope TEXT NOT NULL, name TEXT NOT NULL,
        since TEXT NOT NULL, until TEXT, value TEXT NOT NULL, source TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'fact' CHECK(kind IN ('fact','plan')),
        recorded_at TEXT, closed_at TEXT, closed_source TEXT,
        CHECK(until IS NULL OR since < until),
        CHECK(closed_at IS NULL OR recorded_at IS NULL OR recorded_at <= closed_at)
    )""")
    db.execute("""CREATE INDEX lookup ON revisions(owner,layer,scope,name,kind,since DESC)""")
    db.execute("""CREATE UNIQUE INDEX active_fact ON revisions(owner,layer,scope,name,since)
                  WHERE kind='fact' AND closed_at IS NULL""")
    if tables:
        # v0.1.0 only knew valid time. Preserve NULL for unknown knowledge time.
        db.execute("""INSERT INTO revisions(owner,layer,scope,name,since,value,source)
                      SELECT owner,layer,scope,name,since,value,source FROM versions""")
        db.execute("DROP TABLE versions")
    # Reserve the old name so v0.1 cannot silently recreate a second writable store.
    db.execute("CREATE VIEW versions AS SELECT 1 AS upgrade_required WHERE 0")
