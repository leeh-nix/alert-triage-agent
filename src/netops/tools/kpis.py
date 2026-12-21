"""KPI tool: a downsampled time series of one metric, with summary statistics."""

from __future__ import annotations

import sqlite3
from statistics import fmean

from netops.tools.common import nms_now, parse_ts, require_ne, window
from netops.tools.errors import ToolInputError
from netops.tools.schemas import GetKpiSeriesInput, KpiPoint, KpiSeries, KpiSummary


def _downsample(samples: list[tuple[str, float]], max_points: int) -> list[KpiPoint]:
    """Split the samples into at most ``max_points`` runs of consecutive samples, and average each run.

    Each point carries the timestamp of the first sample in its run. Averaging
    keeps the shape of a slow trend (laser degradation) while cutting the size
    of the response; the summary keeps the exact min and max.
    """
    n = len(samples)
    if n <= max_points:
        return [KpiPoint(ts=ts, value=v) for ts, v in samples]
    points = []
    for i in range(max_points):
        run = samples[i * n // max_points:(i + 1) * n // max_points]
        points.append(KpiPoint(ts=run[0][0], value=round(fmean(v for _, v in run), 3)))
    return points


def get_kpi_series(conn: sqlite3.Connection, params: GetKpiSeriesInput) -> KpiSeries:
    """A metric over the last N minutes for an element (or one of its ports): points plus summary stats.

    An empty or stale series is evidence too: an element that is down or cut
    off stops reporting, which shows as a large ``minutes_since_last_sample``.
    """
    require_ne(conn, params.ne_id)
    if params.port_id is not None:
        owner = conn.execute("SELECT ne_id FROM ports WHERE port_id = ?", (params.port_id,)).fetchone()
        if owner is None or owner[0] != params.ne_id:
            raise ToolInputError(f"Port {params.port_id!r} does not belong to network element {params.ne_id!r}.")

    start, end = window(conn, params.window_minutes)
    port_clause = "port_id IS NULL" if params.port_id is None else "port_id = ?"
    args = [params.ne_id, params.metric, start, end] + ([] if params.port_id is None else [params.port_id])
    samples = [
        (r[0], r[1])
        for r in conn.execute(
            f"SELECT ts, value FROM kpis WHERE ne_id = ? AND metric = ? AND ts >= ? AND ts <= ? "
            f"AND {port_clause} ORDER BY ts",
            args,
        )
    ]

    if not samples and params.port_id is None:
        # A per-port metric asked for at element level would look like a dead
        # element. Say what to ask for instead of returning a misleading blank.
        ports = [r[0] for r in conn.execute(
            "SELECT DISTINCT port_id FROM kpis WHERE ne_id = ? AND metric = ? AND port_id IS NOT NULL "
            "ORDER BY port_id", (params.ne_id, params.metric))]
        if ports:
            raise ToolInputError(
                f"{params.metric} is reported per port on {params.ne_id}; pass port_id, one of: {', '.join(ports)}.")

    values = [v for _, v in samples]
    last_ts = samples[-1][0] if samples else None
    gap = None if last_ts is None else (nms_now(conn) - parse_ts(last_ts)).total_seconds() / 60
    return KpiSeries(
        ne_id=params.ne_id,
        port_id=params.port_id,
        metric=params.metric,
        window_start=start,
        window_end=end,
        points=_downsample(samples, params.max_points),
        summary=KpiSummary(
            count=len(values),
            min=min(values, default=None),
            max=max(values, default=None),
            mean=round(fmean(values), 3) if values else None,
            first=values[0] if values else None,
            last=values[-1] if values else None,
            last_ts=last_ts,
            minutes_since_last_sample=gap,
        ),
    )
