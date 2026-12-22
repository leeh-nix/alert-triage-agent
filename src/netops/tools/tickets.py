"""Write tools: open an incident ticket, acknowledge alarms (docs/PLAN.md §7).

These are the only functions in the project that change the NMS. They do not
decide *whether* they may run: that is the approval gate's job
(``agent/graph.py``, ``agent/guardrails.py``). They do make sure that a write
which got this far is sound:

* ``approved_by`` is a required input, so no record can exist without a name.
* Every ID must exist, checked before anything is written.
* Each tool writes in one transaction (``with conn:``), so a failure half-way
  leaves nothing behind.
"""

from __future__ import annotations

import sqlite3

from netops.tools.common import nms_now, to_ts
from netops.tools.errors import NotFoundError, ToolInputError
from netops.tools.schemas import (
    AcknowledgeAlarmsInput,
    AcknowledgeResult,
    CreateIncidentTicketInput,
    Ticket,
)

# Every table whose ID may be named as a root cause (answer.RootCause.entity_type).
_ENTITY_TABLES = (("network_elements", "ne_id"), ("ports", "port_id"),
                  ("links", "link_id"), ("services", "service_id"))


def _require_entity(conn: sqlite3.Connection, entity_id: str) -> None:
    # Table and column names are the constants above; only the ID is a parameter.
    if not any(conn.execute(f"SELECT 1 FROM {table} WHERE {column} = ?", (entity_id,)).fetchone()
               for table, column in _ENTITY_TABLES):
        raise NotFoundError("network element, port, link or service", entity_id)


def _require_alarms(conn: sqlite3.Connection, alarm_ids: list[str]) -> list[str]:
    """The IDs without duplicates, in order; raises if one does not exist."""
    unique = list(dict.fromkeys(alarm_ids))
    for alarm_id in unique:
        if conn.execute("SELECT 1 FROM alarms WHERE alarm_id = ?", (alarm_id,)).fetchone() is None:
            raise NotFoundError("alarm", alarm_id)
    return unique


def create_incident_ticket(conn: sqlite3.Connection, params: CreateIncidentTicketInput) -> Ticket:
    """Open an incident ticket for a root-cause entity. Changes the NMS: needs human approval."""
    _require_entity(conn, params.root_cause_entity)
    evidence = _require_alarms(conn, params.evidence_alarm_ids)
    existing = conn.execute("SELECT ticket_id FROM tickets WHERE root_cause_entity = ? AND status = 'open'",
                            (params.root_cause_entity,)).fetchone()
    if existing:
        raise ToolInputError(f"{params.root_cause_entity} already has an open ticket: {existing[0]}.")

    created_at = to_ts(nms_now(conn))
    with conn:  # one transaction: commit at the end, roll back on any exception
        number = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] + 1
        ticket_id = f"TCK{number:06d}"
        conn.execute("INSERT INTO tickets (ticket_id, created_at, title, root_cause_entity, summary, status, "
                     "approved_by) VALUES (?,?,?,?,?,'open',?)",
                     (ticket_id, created_at, params.title, params.root_cause_entity, params.summary,
                      params.approved_by))
        conn.executemany("INSERT INTO ticket_alarms VALUES (?,?)", [(ticket_id, a) for a in evidence])
    return Ticket(ticket_id=ticket_id, created_at=created_at, title=params.title,
                  root_cause_entity=params.root_cause_entity, status="open",
                  evidence_alarm_ids=evidence, approved_by=params.approved_by)


def acknowledge_alarms(conn: sqlite3.Connection, params: AcknowledgeAlarmsInput) -> AcknowledgeResult:
    """Mark alarms as seen and being worked on. Does not clear them. Changes the NMS: needs human approval."""
    alarm_ids = _require_alarms(conn, params.alarm_ids)
    done = {r[0] for r in conn.execute("SELECT alarm_id FROM alarm_acks")}
    new = [a for a in alarm_ids if a not in done]
    now = to_ts(nms_now(conn))
    with conn:
        conn.executemany("INSERT INTO alarm_acks VALUES (?,?,?)", [(a, now, params.approved_by) for a in new])
    return AcknowledgeResult(acknowledged=new, already_acknowledged=[a for a in alarm_ids if a in done],
                             approved_by=params.approved_by)
