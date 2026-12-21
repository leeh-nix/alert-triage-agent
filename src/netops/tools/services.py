"""Service tools: which services an entity carries, and the path of one service."""

from __future__ import annotations

import sqlite3

from netops.tools.errors import NotFoundError
from netops.tools.schemas import (
    FindServicesOnInput,
    GetServicePathInput,
    ServiceHop,
    ServicePath,
    ServicesOnEntity,
    ServiceSummary,
)

_SERVICE_COLUMNS = "s.service_id, s.name, s.customer, s.service_type, s.priority"


def _links_for_entity(conn: sqlite3.Connection, entity_id: str) -> tuple[str, list[str]]:
    """Work out what kind of entity an ID is, and which links it covers.

    A link covers itself; a port covers the link plugged into it; an element
    covers every link on any of its ports. IDs are unique across tables in the
    simulator, so the first table that knows the ID wins.
    """
    if conn.execute("SELECT 1 FROM links WHERE link_id = ?", (entity_id,)).fetchone():
        return "link", [entity_id]
    if conn.execute("SELECT 1 FROM ports WHERE port_id = ?", (entity_id,)).fetchone():
        rows = conn.execute("SELECT link_id FROM links WHERE a_port = ? OR b_port = ?", (entity_id, entity_id))
        return "port", [r[0] for r in rows]
    if conn.execute("SELECT 1 FROM network_elements WHERE ne_id = ?", (entity_id,)).fetchone():
        rows = conn.execute(
            """
            SELECT l.link_id FROM links l
            JOIN ports pa ON pa.port_id = l.a_port
            JOIN ports pb ON pb.port_id = l.b_port
            WHERE pa.ne_id = ? OR pb.ne_id = ?
            """,
            (entity_id, entity_id),
        )
        return "network_element", [r[0] for r in rows]
    raise NotFoundError("link, port or network element", entity_id)


def find_services_on(conn: sqlite3.Connection, params: FindServicesOnInput) -> ServicesOnEntity:
    """Services whose path uses a link, a port, or any link of a network element.

    This is how impact is worked out: if an entity has failed, these are the
    services that go down with it (unless they have another path).
    """
    entity_type, link_ids = _links_for_entity(conn, params.entity_id)
    services: list[ServiceSummary] = []
    total = 0
    if link_ids:
        placeholders = ",".join("?" * len(link_ids))
        query = (
            f"SELECT DISTINCT {_SERVICE_COLUMNS} FROM services s "
            f"JOIN service_hops h ON h.service_id = s.service_id "
            f"WHERE h.link_id IN ({placeholders})"
        )
        total = conn.execute(f"SELECT COUNT(*) FROM ({query})", link_ids).fetchone()[0]
        rows = conn.execute(f"{query} ORDER BY s.service_id LIMIT ?", [*link_ids, params.limit])
        services = [ServiceSummary(**dict(r)) for r in rows]
    return ServicesOnEntity(
        entity_id=params.entity_id,
        entity_type=entity_type,
        total=total,
        services=services,
        truncated=total > len(services),
    )


def get_service_path(conn: sqlite3.Connection, params: GetServicePathInput) -> ServicePath:
    """The ordered path of one service, access end first, with the status of each link."""
    svc = conn.execute(
        f"SELECT {_SERVICE_COLUMNS} FROM services s WHERE s.service_id = ?", (params.service_id,)
    ).fetchone()
    if svc is None:
        raise NotFoundError("service", params.service_id)
    hops = conn.execute(
        """
        SELECT h.hop_index, h.link_id, l.status, pa.ne_id AS a_ne, pb.ne_id AS b_ne
        FROM service_hops h
        JOIN links l ON l.link_id = h.link_id
        JOIN ports pa ON pa.port_id = l.a_port
        JOIN ports pb ON pb.port_id = l.b_port
        WHERE h.service_id = ?
        ORDER BY h.hop_index
        """,
        (params.service_id,),
    ).fetchall()

    # A link's a/b ends say nothing about the service's direction, so orient
    # each hop by walking the path: each hop starts where the previous one ended.
    oriented: list[ServiceHop] = []
    for i, hop in enumerate(hops):
        a, b = hop["a_ne"], hop["b_ne"]
        if oriented:
            start = oriented[-1].to_ne_id
        elif i + 1 < len(hops):
            # First hop: start at the end NOT shared with the next hop.
            nxt = {hops[i + 1]["a_ne"], hops[i + 1]["b_ne"]}
            start = b if a in nxt else a
        else:
            start = a
        end = b if start == a else a
        oriented.append(ServiceHop(hop_index=hop["hop_index"], link_id=hop["link_id"],
                                   from_ne_id=start, to_ne_id=end, status=hop["status"]))

    elements = [oriented[0].from_ne_id] + [h.to_ne_id for h in oriented] if oriented else []
    return ServicePath(
        service=ServiceSummary(**dict(svc)),
        elements=elements,
        hops=oriented,
        path_status="down" if any(h.status != "up" for h in oriented) else "up",
    )
