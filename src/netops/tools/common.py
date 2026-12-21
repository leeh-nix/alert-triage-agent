"""Helpers shared by the tools: the NMS clock and ID checks."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from netops.tools.errors import NotFoundError

TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def to_ts(dt: datetime) -> str:
    """Format like the database does, so text comparison in SQL is correct."""
    return dt.astimezone(timezone.utc).strftime(TS_FORMAT)


def parse_ts(ts: str) -> datetime:
    return datetime.strptime(ts, TS_FORMAT).replace(tzinfo=timezone.utc)


def nms_now(conn: sqlite3.Connection) -> datetime:
    """The current time on the simulated NMS clock.

    A scenario is a snapshot, so wall-clock time means nothing here. "Now" is
    the latest moment the NMS has data for: the newest KPI sample, or the
    newest alarm if there are no KPIs. The KPI poller runs until the end of the
    scenario, so this equals the scenario's ``window_end``.
    """
    row = conn.execute(
        "SELECT MAX(t) FROM (SELECT MAX(ts) AS t FROM kpis UNION ALL SELECT MAX(raised_at) FROM alarms)"
    ).fetchone()
    if row[0] is None:
        raise RuntimeError("The NMS database has no KPIs or alarms, so it has no clock.")
    return parse_ts(row[0])


def window(conn: sqlite3.Connection, minutes: int) -> tuple[str, str]:
    """``(start, end)`` timestamps for the last ``minutes`` minutes on the NMS clock."""
    end = nms_now(conn)
    return to_ts(end - timedelta(minutes=minutes)), to_ts(end)


def require_ne(conn: sqlite3.Connection, ne_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM network_elements WHERE ne_id = ?", (ne_id,)).fetchone()
    if row is None:
        raise NotFoundError("network element", ne_id)
    return row
