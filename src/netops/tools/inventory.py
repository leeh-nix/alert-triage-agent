"""Inventory tool: one network element with its ports."""

from __future__ import annotations

import sqlite3

from netops.tools.common import require_ne
from netops.tools.schemas import GetNetworkElementInput, NetworkElementDetail, PortInfo


def get_network_element(conn: sqlite3.Connection, params: GetNetworkElementInput) -> NetworkElementDetail:
    """Inventory record for one network element: type, site, model, software, status, ports.

    Each port shows its link, so the agent can go from an alarm on a port to the link it serves.
    """
    ne = require_ne(conn, params.ne_id)
    # A port is on at most one link; it can be either end, hence the OR.
    ports = conn.execute(
        """
        SELECT p.port_id, p.port_type, p.admin_status, p.oper_status, l.link_id
        FROM ports p
        LEFT JOIN links l ON l.a_port = p.port_id OR l.b_port = p.port_id
        WHERE p.ne_id = ?
        ORDER BY p.port_id
        """,
        (params.ne_id,),
    ).fetchall()
    active = conn.execute(
        "SELECT COUNT(*) FROM alarms WHERE ne_id = ? AND cleared_at IS NULL AND severity != 'cleared'",
        (params.ne_id,),
    ).fetchone()[0]
    return NetworkElementDetail(
        **dict(ne),
        ports=[PortInfo(**dict(p)) for p in ports],
        active_alarm_count=active,
    )
