"""Alarm tools: what is alarming now, and what happened on one element recently."""

from __future__ import annotations

import sqlite3

from netops.tools.common import nms_now, require_ne, to_ts, window
from netops.tools.schemas import (
    SEVERITY_ORDER,
    Alarm,
    AlarmHistory,
    AlarmList,
    GetAlarmHistoryInput,
    ListActiveAlarmsInput,
)

_ALARM_COLUMNS = ("alarm_id, ne_id, port_id, raised_at, cleared_at, severity, "
                  "event_type, probable_cause, description")


def _alarm(row: sqlite3.Row) -> Alarm:
    return Alarm(**dict(row))


def list_active_alarms(conn: sqlite3.Connection, params: ListActiveAlarmsInput) -> AlarmList:
    """List alarms that are still active (not cleared), oldest first, with optional filters.

    Usually the first call of an investigation. Oldest first, because the
    first alarm in a burst is often the root cause.
    """
    # Build the WHERE clause from fixed SQL fragments; values only ever go in
    # as ? parameters, never into the SQL text.
    where = ["cleared_at IS NULL", "severity != 'cleared'"]
    args: list[object] = []
    if params.severity_min is not None:
        allowed = SEVERITY_ORDER[: SEVERITY_ORDER.index(params.severity_min) + 1]
        where.append(f"severity IN ({','.join('?' * len(allowed))})")
        args.extend(allowed)
    if params.ne_id is not None:
        require_ne(conn, params.ne_id)
        where.append("ne_id = ?")
        args.append(params.ne_id)
    if params.since is not None:
        where.append("raised_at >= ?")
        args.append(to_ts(params.since))
    clause = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) FROM alarms WHERE {clause}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT {_ALARM_COLUMNS} FROM alarms WHERE {clause} "
        "ORDER BY raised_at, alarm_id LIMIT ? OFFSET ?",
        [*args, params.limit, params.offset],
    ).fetchall()
    end = params.offset + len(rows)
    return AlarmList(
        nms_time=to_ts(nms_now(conn)),
        total=total,
        alarms=[_alarm(r) for r in rows],
        next_offset=end if end < total else None,
    )


def get_alarm_history(conn: sqlite3.Connection, params: GetAlarmHistoryInput) -> AlarmHistory:
    """All alarms (active and cleared) raised on one element in the last N minutes, oldest first.

    Shows flapping (repeated raise/clear) and what an element reported just
    before it went quiet.
    """
    require_ne(conn, params.ne_id)
    start, end = window(conn, params.window_minutes)
    clause = "ne_id = ? AND raised_at >= ? AND raised_at <= ?"
    args = (params.ne_id, start, end)
    total = conn.execute(f"SELECT COUNT(*) FROM alarms WHERE {clause}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT {_ALARM_COLUMNS} FROM alarms WHERE {clause} ORDER BY raised_at, alarm_id LIMIT ?",
        (*args, params.limit),
    ).fetchall()
    return AlarmHistory(
        ne_id=params.ne_id,
        window_start=start,
        window_end=end,
        total=total,
        alarms=[_alarm(r) for r in rows],
        truncated=total > len(rows),
    )
