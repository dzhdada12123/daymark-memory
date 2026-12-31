"""Daymark Memory. The host supplies trusted scope and routing decisions."""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from .schema import VERSION, initialize


class Layer(StrEnum):
    """Five namespaces for records. WORKING is the only one cleared by finish()."""

    WORKING = "working"
    EPISODE = "episode"
    FACT = "fact"
    PROCEDURE = "procedure"
    CORE = "core"


@dataclass(frozen=True)
class Key:
    """A logical record within a user. Scope identifies a task or project."""

    layer: Layer
    name: str
    scope: str = ""

    def __post_init__(self):
        if not isinstance(self.layer, Layer) or not self.name.strip():
            raise ValueError("invalid layer or name")
        if self.layer == Layer.WORKING and not self.scope.strip():
            raise ValueError("working memory needs a task scope")


@dataclass(frozen=True)
class Evidence:
    """A selected version with provenance and UTC timestamps.

    since and until describe validity. recorded_at is the knowledge time and
    can be unknown for migrated data. Keep revision_id for explicit corrections.
    """

    key: Key
    value: str
    source: str
    since: str
    revision_id: str = ""
    recorded_at: str | None = None
    until: str | None = None


def instant(at):
    """Use a fixed-width UTC representation so SQLite text order follows time."""
    if not isinstance(at, datetime) or at.utcoffset() is None:
        raise ValueError("timezone required")
    return at.astimezone(UTC).isoformat(timespec="microseconds")


class Memory:
    """One SQLite connection bound to a host-authenticated user.

    Opening a file upgrades its schema when needed. Pass ":memory:" for an
    isolated store, and close the connection after its tools have finished.
    read_only requires an existing, current-schema file and skips migrations.
    """

    def __init__(self, path, user, *, clock=None, read_only=False):
        if not user.strip():
            raise ValueError("user required")
        self.clock = clock if clock is not None else lambda: datetime.now(UTC)
        self.user = user
        if read_only:
            path = Path(path).resolve().as_uri() + "?mode=ro"
        self.db = sqlite3.connect(path, uri=read_only)
        try:
            if read_only:
                if self.db.execute("PRAGMA user_version").fetchone() != (VERSION,):
                    raise ValueError("read-only access requires a current Daymark schema")
                self.db.execute("SELECT id, recorded_at FROM revisions LIMIT 0")
            else:
                self.db.execute("PRAGMA secure_delete=ON")
                initialize(self.db)
        except BaseException:
            self.db.close()
            raise

    def close(self):
        """Release the shared connection, including access by experience stores."""
        self.db.close()

    def _id(self, key):
        return self.user, key.layer.value, key.scope, key.name

    def has_fact_versions(self, key):
        """Include every historical version, even closed or expired ones, excluding plans."""
        row = self.db.execute(
            """SELECT 1 FROM revisions
               WHERE owner=? AND layer=? AND scope=? AND name=? AND kind='fact' LIMIT 1""",
            self._id(key),
        ).fetchone()
        return row is not None

    def _single_fact_version(self, key):
        """A closed or expired version can still be relevant to a follow-up read."""
        rows = self.db.execute(
            """SELECT 1 FROM revisions
               WHERE owner=? AND layer=? AND scope=? AND name=? AND kind='fact' LIMIT 2""",
            self._id(key),
        )
        return len(rows.fetchall()) == 1

    def _close_revision(self, key, revision_id, kind, now, source):
        # A revision ID alone cannot authorize a change across users or scopes.
        result = self.db.execute(
            """UPDATE revisions SET closed_at=?,closed_source=?
               WHERE owner=? AND layer=? AND scope=? AND name=? AND id=? AND kind=?
                 AND closed_at IS NULL AND (recorded_at IS NULL OR recorded_at<=?)""",
            (now, source, *self._id(key), revision_id, kind, now),
        )
        if not result.rowcount:
            raise ValueError("No matching active revision")

    def remember(self, key, value, *, source, confirmed=False, at=None, until=None, replaces=None):
        """Append a confirmed fact, returning False for an unconfirmed proposal.

        Use at for a normal change. To correct a past assertion, also pass its
        revision ID as replaces. Closing and inserting share one transaction.
        """
        if confirmed is not True:
            return False
        if not source.strip() or not value.strip():
            raise ValueError("source and value required")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = instant(self.clock())
            since = now if at is None else instant(at)
            end = None if until is None else instant(until)
            if end is not None and end <= since:
                raise ValueError("until must be after the effective start")
            if replaces is not None:
                self._close_revision(key, replaces, "fact", now, source)
            self.db.execute(
                """INSERT INTO revisions(owner,layer,scope,name,since,value,source,recorded_at,until)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (*self._id(key), since, value, source, now, end),
            )
        return True

    def prepare(self, keys, *, as_of=None, known_at=None, max_chars=512):
        """Select one fact per key, valid at as_of and known at known_at.

        Duplicate keys keep their first position. A value that exceeds the
        remaining character budget is skipped whole so later keys may fit.
        """
        if max_chars < 0:
            raise ValueError("negative budget")
        now = instant(self.clock())
        valid = now if as_of is None else instant(as_of)
        known = now if known_at is None else instant(known_at)
        evidence = []
        for key in dict.fromkeys(keys):
            row = self._fact(key, valid, known, known_at is None)
            if row and len(row[0]) <= max_chars:
                evidence.append(Evidence(key, *row))
                max_chars -= len(row[0])
        return evidence

    def _fact(self, key, valid, known, include_unknown):
        # Both intervals are half-open. Sort after filtering so that an expired
        # override reveals the earlier preference. An explicit knowledge query
        # must never infer a recording date for a legacy row.
        return self.db.execute(
            """SELECT value,source,since,id,recorded_at,until FROM revisions
               WHERE owner=? AND layer=? AND scope=? AND name=? AND kind='fact'
                 AND since<=? AND (until IS NULL OR ?<until)
                 AND (recorded_at<=? OR (recorded_at IS NULL AND ?))
                 AND (closed_at IS NULL OR ?<closed_at)
               ORDER BY since DESC LIMIT 1""",
            (*self._id(key), valid, valid, known, include_unknown, known),
        ).fetchone()

    def plan(self, key, value, *, at, source, confirmed=False):
        """Record an intention, never a fact. Return its ID only after confirmation."""
        if confirmed is not True:
            return None
        if not source.strip() or not value.strip():
            raise ValueError("source and value required")
        plan_id = uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute(
                """INSERT INTO revisions(id,owner,layer,scope,name,since,value,source,recorded_at,kind)
                   VALUES(?,?,?,?,?,?,?,?,?,'plan')""",
                (plan_id, *self._id(key), instant(at), value, source, instant(self.clock())),
            )
        return plan_id

    def plans(self, key, *, known_at=None):
        """Return uncancelled intentions in scheduled order, including overdue ones."""
        known = instant(self.clock() if known_at is None else known_at)
        rows = self.db.execute(
            """SELECT value,source,since,id,recorded_at FROM revisions
               WHERE owner=? AND layer=? AND scope=? AND name=? AND kind='plan'
                 AND recorded_at<=? AND (closed_at IS NULL OR ?<closed_at)
               ORDER BY since,recorded_at,id""",
            (*self._id(key), known, known),
        )
        return [Evidence(key, *row) for row in rows]

    def cancel_plan(self, key, plan_id, *, source, confirmed=False):
        """Close an intention while retaining prior knowledge views."""
        if confirmed is not True:
            return False
        if not source.strip():
            raise ValueError("source required")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self._close_revision(key, plan_id, "plan", instant(self.clock()), source)
        return True

    def forget(self, key):
        """Delete all versions and plans. Count only directly deleted revisions.

        Linked experiences and corrections cascade. The host authorizes this
        operation and is responsible for any separate backups.
        """
        with self.db:
            return self.db.execute(
                """DELETE FROM revisions
                WHERE owner=? AND layer=? AND scope=? AND name=?""",
                self._id(key),
            ).rowcount

    def finish(self, task):
        """Delete WORKING records for this user and task, including past versions."""
        with self.db:
            return self.db.execute(
                """DELETE FROM revisions
                WHERE owner=? AND layer=? AND scope=?""",
                (self.user, Layer.WORKING.value, task),
            ).rowcount

    def experiences(self, scope: str):
        """Bind an experience store to one host-authorized project."""
        from .experience import ExperienceStore

        return ExperienceStore(self, scope)
