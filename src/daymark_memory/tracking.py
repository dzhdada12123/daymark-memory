"""A confirmed daily total is an episode. Missing days must not inherit yesterday's value."""

import json
from datetime import UTC, date, datetime, time, timedelta

from . import Key, Layer, instant


def _day(s):
    day = date.fromisoformat(s)
    if day.isoformat() != s:
        raise ValueError("use YYYY-MM-DD")
    return datetime.combine(day, time.min, UTC)


class DailyTrack:
    """One nonnegative integral total per UTC day, owner, scope, name and unit."""

    def __init__(self, memory, scope, name, unit):
        if not name.strip() or not unit.strip():
            raise ValueError("track name and unit required")
        self.memory = memory
        self.name = name
        self.unit = unit
        self.key = Key(Layer.EPISODE, "daily:" + json.dumps([name, unit]), scope)

    def record(self, day, value, *, source, confirmed=False, replaces=None):
        """Write a daily total. A correction must name the live revision for that day."""
        if confirmed is not True:
            return None
        start = _day(day)
        if type(value) is not int or value < 0 or start > self.memory.clock():
            raise ValueError("invalid daily total or future observation")
        if replaces is not None:
            existing = self.memory.prepare([self.key], as_of=start)
            if not existing or existing[0].revision_id != replaces:
                raise ValueError("revision must belong to the same day")
        self.memory.remember(
            self.key,
            str(value),
            source=source,
            at=start,
            until=start + timedelta(days=1),
            replaces=replaces,
            confirmed=True,
        )
        return self.memory.prepare([self.key], as_of=start)[0].revision_id

    def summary(self, start_date, end_date, *, known_at=None):
        """Aggregate inclusively in one snapshot. Unreported days do not imply zero."""
        return self._summary(start_date, end_date, known_at, details=False)[0]

    def _summary(self, start_date, end_date, known_at, *, details):
        """Read totals and their provenance from one scoped SQLite statement."""
        start, end = _day(start_date), _day(end_date)
        days = (end - start).days + 1
        now = self.memory.clock()
        known = now if known_at is None else known_at
        stamp = instant(known)
        if not 1 <= days <= 366 or end > now or known > now:
            raise ValueError("range must cover 1–366 days and not extend into the future")
        # Only the revision visible at the requested knowledge time counts.
        rows = self.memory.db.execute(
            """SELECT value, substr(since,1,10), source FROM revisions
               WHERE owner=? AND layer=? AND scope=? AND name=? AND kind='fact'
               AND since BETWEEN ? AND ? AND recorded_at<=?
               AND (closed_at IS NULL OR ?<closed_at) ORDER BY since""",
            (*self.memory._id(self.key), instant(start), instant(end), stamp, stamp),
        ).fetchall()
        result = dict(
            name=self.name,
            unit=self.unit,
            start_date=start_date,
            end_date=end_date,
            logged_days=len(rows),
            missing_days=days - len(rows),
            total=sum(int(row[0]) for row in rows) if rows else None,
        )

        if details:
            # Do not expand a sparse year into hundreds of dates in the model context.
            if days <= 14:
                result["daily_totals"] = {day: int(value) for value, day, _ in rows}
            logged = {day for _, day, _ in rows}
            zero = [day for value, day, _ in rows if int(value) == 0]
            result["zero_days"] = len(zero)
            if len(zero) <= 14:
                result["zero_dates"] = zero
            if result["missing_days"] <= 14:
                result["missing_dates"] = [
                    day
                    for i in range(days)
                    if (day := (start.date() + timedelta(days=i)).isoformat()) not in logged
                ]
        return result, tuple(row[2] for row in rows)

    def forget(self):
        """Host-only deletion covering original observations and their corrections."""
        return self.memory.forget(self.key)
