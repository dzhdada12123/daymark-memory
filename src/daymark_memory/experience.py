"""A host-controlled log of attempts and corrections, scoped to one project."""

import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime

from . import Evidence, Key, Layer, Memory, instant


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected nonempty text")
    return value


def _tools(tools):
    if not isinstance(tools, dict):
        raise ValueError("expected tool names mapped to exact versions")
    return {_text(k): _text(v) for k, v in tools.items()}


@dataclass(frozen=True)
class Verification:
    """Supply this from a trusted outcome checker, never from model output."""

    source: str
    passed: bool
    reason: str = ""

    def __post_init__(self):
        _text(self.source)
        if type(self.passed) is not bool or not isinstance(self.reason, str):
            raise ValueError("invalid verification")
        if not self.passed:
            _text(self.reason)


@dataclass(frozen=True)
class Event:
    """A recorded attempt or an annotation targeting an earlier attempt."""

    event_id: str
    occurred_at: str
    recorded_at: str
    source: str
    steps: tuple[str, ...]
    tools: dict[str, str]
    preference_id: str | None
    until: str | None
    verification: Verification | None
    corrects: str | None
    correction: str | None

    @property
    def outcome(self):
        """Classify the original event independently of later reuse decisions."""
        if self.corrects is not None:
            return "correction"
        if self.verification is None:
            return "unverified"
        return "success" if self.verification.passed else "failure"


@dataclass(frozen=True)
class Stats:
    """Counts of recorded attempts. Corrections are excluded from all totals."""

    attempts: int
    successes: int
    failures: int
    unverified: int


@dataclass(frozen=True)
class Recall:
    """Usable attempts and counts by first rejection reason within this scope."""

    matches: tuple[Event, ...]
    excluded: dict[str, int]


def _reject(event, tools, valid, corrected):
    if event.outcome != "success":
        return event.outcome
    if corrected:
        return "corrected"
    if event.until is not None and valid >= event.until:
        return "expired"
    if not event.tools.keys() <= tools.keys():
        return "tool_missing"
    if any(tools[name] != version for name, version in event.tools.items()):
        return "tool_version"
    return None


class ExperienceStore:
    """Record task evidence in a project using the parent Memory connection."""

    def __init__(self, memory: Memory, scope: str):
        self._memory = memory
        self._scope = _text(scope)

    def _key(self, task):
        return self._memory.user, self._scope, _text(task)

    def record(
        self,
        task,
        event_id,
        *,
        steps,
        tools,
        source,
        verification=None,
        preference: Evidence | None = None,
        at: datetime | None = None,
        until=None,
        confirmed=False,
    ):
        """Record one confirmed attempt. Only a new insertion returns True.

        Use the same ID and payload when replaying an event. Changed payloads
        conflict. Bind a preference to its exact revision when reuse depends
        on that value. Only a positive host verification qualifies for reuse.
        """
        if confirmed is not True:
            return False
        if not isinstance(steps, (list, tuple)) or not steps:
            raise ValueError("steps required")
        if verification is not None and not isinstance(verification, Verification):
            raise ValueError("expected host verification")
        payload = dict(
            source=_text(source),
            steps=[_text(s) for s in steps],
            tools=_tools(tools),
            verification=asdict(verification) if verification else None,
            at=instant(at) if at is not None else None,
            until=instant(until) if until is not None else None,
        )
        return self._insert(task, event_id, payload, preference=preference)

    def correct(self, task, event_id, target, text, *, source, confirmed=False):
        """Attach feedback to target and exclude it from subsequent reuse.

        A revised procedure needs its own verified attempt before it can match.
        """
        if confirmed is not True:
            return False
        return self._insert(
            task,
            event_id,
            dict(source=_text(source), correction=_text(text)),
            corrects=_text(target),
        )

    def _insert(self, task, event_id, payload, *, preference=None, corrects=None):
        key = self._key(task)
        event = (*key, _text(event_id))
        db = self._memory.db
        pref = None if preference is None else _text(preference.revision_id)
        data = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        with db:
            db.execute("BEGIN IMMEDIATE")
            # Check replays before consulting the current clock and preference.
            # A later preference change must not invalidate an identical retry.
            old = db.execute(
                """SELECT payload,preference_id,corrects FROM experiences
                                WHERE owner=? AND scope=? AND task=? AND event_id=?""",
                event,
            ).fetchone()
            if old:
                if old != (data, pref, corrects):
                    raise ValueError("conflicting event ID")
                return False
            now = instant(self._memory.clock())
            occurred = payload.get("at") or now
            if occurred > now or (payload.get("until") and payload["until"] <= occurred):
                raise ValueError("invalid execution time or expiry")
            if (
                corrects is not None
                and not db.execute(
                    """SELECT 1 FROM experiences WHERE owner=? AND scope=? AND task=?
                   AND event_id=? AND corrects IS NULL AND recorded_at<=?""",
                    (*key, corrects, now),
                ).fetchone()
            ):
                raise ValueError("unknown attempt")
            if pref is not None:
                if preference.key.layer != Layer.FACT or preference.key.scope != self._scope:
                    raise ValueError("invalid preference")
                current = self._memory.prepare(
                    [preference.key], as_of=datetime.fromisoformat(occurred), max_chars=2**63 - 1
                )
                if not current or current[0].revision_id != pref:
                    raise ValueError("invalid preference")
            db.execute(
                """INSERT INTO experiences
                    (owner,scope,task,event_id,recorded_at,occurred_at,payload,preference_id,corrects)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                (*event, now, occurred, data, pref, corrects),
            )
        return True

    def history(self, task):
        """Return all attempts and corrections, newest execution first, for auditing."""
        rows = self._memory.db.execute(
            """SELECT event_id,occurred_at,recorded_at,payload,
            preference_id,corrects FROM experiences WHERE owner=? AND scope=? AND task=?
            ORDER BY occurred_at DESC, recorded_at DESC, rowid DESC""",
            self._key(task),
        )
        return [self._decode(*r) for r in rows]

    @staticmethod
    def _decode(event_id, at, known, raw, pref, target):
        data = json.loads(raw)
        check = Verification(**data["verification"]) if data.get("verification") else None
        return Event(
            event_id,
            at,
            known,
            data["source"],
            tuple(data.get("steps", ())),
            data.get("tools", {}),
            pref,
            data.get("until"),
            check,
            target,
            data.get("correction"),
        )

    def recall(self, task, *, tools, as_of=None, known_at=None, require_preference=None, limit=3):
        """Return compatible, verified attempts in descending execution order.

        as_of and known_at also govern corrections and preference selection.
        The host supplies the tool versions for that environment. limit bounds
        returned matches. Rejection counts cover all visible attempts.
        """
        if type(limit) is not int or limit < 1:
            raise ValueError("positive limit required")
        if require_preference is not None:
            _text(require_preference)
        tools = _tools(tools)
        now = instant(self._memory.clock())
        valid = now if as_of is None else instant(as_of)
        known = now if known_at is None else instant(known_at)
        excluded = Counter()
        matches = []
        preferences = {}
        # Keep both the attempts and the linked fact lookups on the same SQLite snapshot.
        with self._memory.db as db:
            db.execute("BEGIN")
            rows = db.execute(
                """
                SELECT e.event_id,e.occurred_at,e.recorded_at,e.payload,e.preference_id,
                       e.corrects,p.name,EXISTS(
                         SELECT 1 FROM experiences c WHERE c.owner=e.owner AND c.scope=e.scope
                         AND c.task=e.task AND c.corrects=e.event_id
                         AND c.occurred_at<=? AND c.recorded_at<=?)
                FROM experiences e LEFT JOIN revisions p
                  ON p.id=e.preference_id AND p.owner=e.owner AND p.scope=e.scope AND p.layer='fact'
                WHERE e.owner=? AND e.scope=? AND e.task=? AND e.corrects IS NULL
                  AND e.occurred_at<=? AND e.recorded_at<=?
                ORDER BY e.occurred_at DESC,e.recorded_at DESC,e.rowid DESC
            """,
                (valid, known, *self._key(task), valid, known),
            )
            for *fields, name, corrected in rows:
                event = self._decode(*fields)
                reason = _reject(event, tools, valid, corrected)
                if not reason and require_preference is not None and name != require_preference:
                    reason = "preference"
                if not reason and event.preference_id is not None:
                    if name is not None and name not in preferences:
                        key = Key(Layer.FACT, name, self._scope)
                        row = self._memory._fact(key, valid, known, known_at is None)
                        preferences[name] = Evidence(key, *row).revision_id if row else None
                    if preferences.get(name) != event.preference_id:
                        reason = "preference"
                if reason:
                    excluded[reason] += 1
                elif len(matches) < limit:
                    matches.append(event)
        return Recall(tuple(matches), dict(excluded))

    def stats(self, task):
        """Count outcomes at recording time, even if an attempt later expired."""
        outcomes = [e.outcome for e in self.history(task) if not e.corrects]
        return Stats(
            len(outcomes),
            outcomes.count("success"),
            outcomes.count("failure"),
            outcomes.count("unverified"),
        )

    def forget(self, task):
        """Delete the task's complete history and count cascaded corrections too."""
        db = self._memory.db
        with db:
            before = db.total_changes
            db.execute(
                "DELETE FROM experiences WHERE owner=? AND scope=? AND task=?", self._key(task)
            )
            return db.total_changes - before
