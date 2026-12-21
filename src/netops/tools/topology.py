"""Topology tools: who is connected to whom, and over which link."""

from __future__ import annotations

import sqlite3
from collections import deque

from netops.tools.common import require_ne
from netops.tools.errors import NotFoundError
from netops.tools.schemas import (
    GetLinkInput,
    GetNeighborsInput,
    LinkDetail,
    LinkSummary,
    Neighbor,
    NeighborList,
)

MAX_NEIGHBORS = 100

# Every link with the element at each end. Used by both tools below.
_LINK_ENDS_SQL = """
    SELECT l.link_id, pa.ne_id AS a_ne_id, l.a_port, pb.ne_id AS b_ne_id, l.b_port,
           l.medium, l.status, l.capacity_gbps, l.length_km,
           pa.oper_status AS a_port_oper_status, pb.oper_status AS b_port_oper_status
    FROM links l
    JOIN ports pa ON pa.port_id = l.a_port
    JOIN ports pb ON pb.port_id = l.b_port
"""


def _links_of(conn: sqlite3.Connection, ne_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        _LINK_ENDS_SQL + " WHERE pa.ne_id = ? OR pb.ne_id = ? ORDER BY l.link_id", (ne_id, ne_id)
    ).fetchall()


def get_neighbors(conn: sqlite3.Connection, params: GetNeighborsInput) -> NeighborList:
    """Elements within ``depth`` hops of an element, and the links between them.

    Use it to see what sits upstream or downstream of an alarming element: a
    neighbour that is down or unreachable often explains the alarm.
    """
    require_ne(conn, params.ne_id)
    # Breadth-first search, so each element is reported at its shortest distance.
    distance = {params.ne_id: 0}
    links: dict[str, LinkSummary] = {}
    queue = deque([params.ne_id])
    truncated = False
    while queue:
        current = queue.popleft()
        if distance[current] == params.depth:
            continue
        for row in _links_of(conn, current):
            other = row["b_ne_id"] if row["a_ne_id"] == current else row["a_ne_id"]
            links.setdefault(row["link_id"], LinkSummary(**{k: row[k] for k in LinkSummary.model_fields}))
            if other not in distance:
                if len(distance) > MAX_NEIGHBORS:
                    truncated = True
                    continue
                distance[other] = distance[current] + 1
                queue.append(other)

    found = [ne for ne in distance if ne != params.ne_id]
    rows = {
        r["ne_id"]: r
        for r in conn.execute(
            f"SELECT ne_id, name, ne_type, site, status FROM network_elements "
            f"WHERE ne_id IN ({','.join('?' * len(found))})",
            found,
        )
    } if found else {}
    neighbors = sorted(
        (Neighbor(**dict(rows[ne]), distance=distance[ne]) for ne in found),
        key=lambda n: (n.distance, n.ne_id),
    )
    # Only report links whose both ends were reached, so the list matches the neighbours.
    reached = set(distance)
    kept = [l for l in links.values() if l.a_ne_id in reached and l.b_ne_id in reached]
    return NeighborList(
        ne_id=params.ne_id,
        depth=params.depth,
        neighbors=neighbors,
        links=sorted(kept, key=lambda l: l.link_id),
        truncated=truncated,
    )


def get_link(conn: sqlite3.Connection, params: GetLinkInput) -> LinkDetail:
    """One link: its two ends (element and port), medium, capacity, status and how many services use it."""
    row = conn.execute(_LINK_ENDS_SQL + " WHERE l.link_id = ?", (params.link_id,)).fetchone()
    if row is None:
        raise NotFoundError("link", params.link_id)
    services = conn.execute(
        "SELECT COUNT(DISTINCT service_id) FROM service_hops WHERE link_id = ?", (params.link_id,)
    ).fetchone()[0]
    return LinkDetail(**dict(row), service_count=services)
