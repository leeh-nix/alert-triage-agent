"""Tests for the write tools: what they store, and what they refuse.

The approval gate itself is tested in test_guardrails_contract.py (the rule)
and test_approval.py (the graph around it).
"""

from __future__ import annotations

import sqlite3

import pytest
from pydantic import ValidationError

from netops.db.store import connect_for_writes
from netops.tools.errors import NotFoundError, ToolInputError
from netops.tools.schemas import AcknowledgeAlarmsInput, CreateIncidentTicketInput
from netops.tools.tickets import acknowledge_alarms, create_incident_ticket

TICKET = dict(title="fibre_cut on link L2", root_cause_entity="L2", summary="LOS on AGG1-P2.",
              evidence_alarm_ids=["ALM3", "ALM5"], approved_by="dana")


@pytest.fixture
def rw(tiny_db):
    conn = connect_for_writes(tiny_db)
    yield conn
    conn.close()


def test_ticket_is_stored_with_its_evidence_and_approver(rw):
    out = create_incident_ticket(rw, CreateIncidentTicketInput(**TICKET))
    row = rw.execute("SELECT * FROM tickets").fetchone()
    assert out.ticket_id == row["ticket_id"] == "TCK000001"
    assert (row["root_cause_entity"], row["status"], row["approved_by"]) == ("L2", "open", "dana")
    assert row["created_at"] == "2026-01-15T10:30:00Z"  # the NMS clock, not wall-clock time
    linked = [r[0] for r in rw.execute("SELECT alarm_id FROM ticket_alarms ORDER BY alarm_id")]
    assert linked == ["ALM3", "ALM5"]


@pytest.mark.parametrize("entity", ["L2", "AGG1", "AGG1-P2", "SVC1"])
def test_ticket_accepts_every_kind_of_root_cause_entity(rw, entity):
    out = create_incident_ticket(rw, CreateIncidentTicketInput(**TICKET | {"root_cause_entity": entity}))
    assert out.root_cause_entity == entity


def test_ticket_for_an_unknown_entity_or_alarm_is_refused_and_nothing_is_stored(rw):
    with pytest.raises(NotFoundError, match="L99"):
        create_incident_ticket(rw, CreateIncidentTicketInput(**TICKET | {"root_cause_entity": "L99"}))
    with pytest.raises(NotFoundError, match="ALM99"):
        create_incident_ticket(rw, CreateIncidentTicketInput(**TICKET | {"evidence_alarm_ids": ["ALM3", "ALM99"]}))
    assert rw.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0


def test_second_open_ticket_for_the_same_entity_is_refused(rw):
    create_incident_ticket(rw, CreateIncidentTicketInput(**TICKET))
    with pytest.raises(ToolInputError, match="TCK000001"):
        create_incident_ticket(rw, CreateIncidentTicketInput(**TICKET))


def test_acknowledge_records_who_and_does_not_clear_the_alarm(rw):
    out = acknowledge_alarms(rw, AcknowledgeAlarmsInput(alarm_ids=["ALM3", "ALM4"], approved_by="dana"))
    assert out.acknowledged == ["ALM3", "ALM4"] and out.already_acknowledged == []
    rows = rw.execute("SELECT alarm_id, acknowledged_by FROM alarm_acks ORDER BY alarm_id").fetchall()
    assert [tuple(r) for r in rows] == [("ALM3", "dana"), ("ALM4", "dana")]
    assert rw.execute("SELECT cleared_at FROM alarms WHERE alarm_id='ALM3'").fetchone()[0] is None


def test_acknowledging_twice_keeps_the_first_record(rw):
    acknowledge_alarms(rw, AcknowledgeAlarmsInput(alarm_ids=["ALM3"], approved_by="dana"))
    out = acknowledge_alarms(rw, AcknowledgeAlarmsInput(alarm_ids=["ALM3", "ALM4", "ALM4"], approved_by="sam"))
    assert out.acknowledged == ["ALM4"] and out.already_acknowledged == ["ALM3"]
    assert rw.execute("SELECT acknowledged_by FROM alarm_acks WHERE alarm_id='ALM3'").fetchone()[0] == "dana"


def test_acknowledging_an_unknown_alarm_changes_nothing(rw):
    with pytest.raises(NotFoundError, match="ALM99"):
        acknowledge_alarms(rw, AcknowledgeAlarmsInput(alarm_ids=["ALM3", "ALM99"], approved_by="dana"))
    assert rw.execute("SELECT COUNT(*) FROM alarm_acks").fetchone()[0] == 0


@pytest.mark.parametrize("approver", [None, "", "   "])
def test_a_write_without_a_named_approver_is_invalid(approver):
    with pytest.raises(ValidationError, match="approved_by"):
        AcknowledgeAlarmsInput(alarm_ids=["ALM3"], approved_by=approver)


def test_scenario_databases_from_before_day_4_can_still_be_written(tiny_db):
    old = sqlite3.connect(tiny_db)
    old.executescript("DROP TABLE alarm_acks; DROP TABLE ticket_alarms;")
    old.close()
    conn = connect_for_writes(tiny_db)
    assert create_incident_ticket(conn, CreateIncidentTicketInput(**TICKET)).status == "open"
    conn.close()


def test_opening_a_missing_database_for_writes_does_not_create_it(tmp_path):
    with pytest.raises(FileNotFoundError):
        connect_for_writes(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()
