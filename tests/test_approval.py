"""The approval gate end to end: propose, pause, ask, and only then write.

The database is real, so "nothing was written" is checked by counting rows,
not by trusting the graph's own log. The guardrails are the stand-ins, except
that ``require_approval`` here really blocks: that rule is what is under test.
"""

from __future__ import annotations

import dataclasses

import anyio
import pytest
from langgraph.types import Command

from fakes import GOOD_REPORT, STAND_IN, report_msg

from netops.agent import graph as graph_module
from netops.agent.actions import proposed_writes
from netops.agent.answer import RootCause
from netops.agent.graph import AgentContext, build_graph, initial_state, make_checkpointer
from netops.agent.guardrails import WRITE_TOOLS, GuardrailViolation
from netops.agent.llm import FakeChat, Message, fake_tool_call
from netops.agent.nms_client import connect_nms
from netops.db.store import connect_readonly
from netops.mcp_server import build_server


def _gate(name, approved):
    if name in WRITE_TOOLS and name not in approved:
        raise GuardrailViolation(f"{name} needs approval")


GUARDS = dataclasses.replace(STAND_IN, require_approval=_gate)
EVIDENCE = [fake_tool_call("list_active_alarms"), fake_tool_call("find_services_on", entity_id="L2"),
            Message(role="assistant", text="done")]


def writes_in(db):
    conn = connect_readonly(db)
    try:
        return tuple(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("tickets", "alarm_acks"))
    finally:
        conn.close()


def run_with_decision(db, decision, script=None, report=GOOD_REPORT):
    """Run to the pause, check that nothing is written yet, then resume with ``decision``."""
    opened = []

    def writer():
        opened.append(True)
        return connect_nms(build_server(db, writes=True))

    async def go():
        async with connect_nms(build_server(db)) as tools:
            ctx = AgentContext(llm=FakeChat(script or [*EVIDENCE, report_msg(report)]), tools=tools,
                               guardrails=GUARDS, connect_writer=writer)
            graph = build_graph(make_checkpointer())
            config = {"configurable": {"thread_id": "t"}}
            paused = await graph.ainvoke(initial_state(), config, context=ctx)
            assert writes_in(db) == (0, 0) and not opened   # not even a write connection exists
            if "__interrupt__" not in paused:
                return paused, None
            payload = paused["__interrupt__"][0].value
            return await graph.ainvoke(Command(resume=decision), config, context=ctx), payload

    state, payload = anyio.run(go)
    return state, payload, opened


# --- What is proposed --------------------------------------------------------------------


def test_actions_are_built_from_the_report_by_code():
    ticket, ack = proposed_writes(GOOD_REPORT, ungrounded_ids=[])
    assert ticket.tool == "create_incident_ticket"
    assert ticket.args["root_cause_entity"] == "L2" and ticket.args["evidence_alarm_ids"] == ["ALM3"]
    assert "SVC1" in ticket.args["summary"] and GOOD_REPORT.evidence[0] in ticket.args["summary"]
    assert ack.tool == "acknowledge_alarms" and ack.args == {"alarm_ids": ["ALM3", "ALM4", "ALM5"]}


def test_no_approver_is_filled_in_before_approval():
    assert all("approved_by" not in a.args for a in proposed_writes(GOOD_REPORT, []))


def test_one_ticket_per_root_cause():
    two = GOOD_REPORT.model_copy(update={"root_causes": [
        *GOOD_REPORT.root_causes,
        RootCause(entity_type="network_element", entity_id="GNB1", fault_type="fan_failure", confidence=0.6)]})
    tickets = [a for a in proposed_writes(two, []) if a.tool == "create_incident_ticket"]
    assert [t.args["root_cause_entity"] for t in tickets] == ["L2", "GNB1"]


def test_an_alarm_free_fault_cites_its_symptoms_as_evidence():
    report = GOOD_REPORT.model_copy(update={"root_alarm_ids": []})
    assert proposed_writes(report, [])[0].args["evidence_alarm_ids"] == ["ALM4", "ALM5"]


@pytest.mark.parametrize("report, ungrounded", [
    (GOOD_REPORT, ["ALM999"]),                                   # cites something no tool returned
    (GOOD_REPORT.model_copy(update={"root_causes": []}), []),    # nothing found
])
def test_a_report_we_cannot_stand_behind_proposes_nothing(report, ungrounded):
    assert proposed_writes(report, ungrounded) == []


# --- The gate ------------------------------------------------------------------------------


def test_approved_actions_run_and_record_the_approver(tiny_db):
    state, payload, _ = run_with_decision(tiny_db, {"approved": [0, 1], "approved_by": "dana"})
    assert [a["tool"] for a in payload["actions"]] == ["create_incident_ticket", "acknowledge_alarms"]
    assert [e.status for e in state["write_log"]] == ["ok", "ok"]
    assert writes_in(tiny_db) == (1, 3)
    conn = connect_readonly(tiny_db)
    assert conn.execute("SELECT approved_by FROM tickets").fetchone()[0] == "dana"
    conn.close()


def test_only_the_approved_action_runs(tiny_db):
    state, _, _ = run_with_decision(tiny_db, {"approved": [1], "approved_by": "dana"})
    assert [e.name for e in state["write_log"]] == ["acknowledge_alarms"]
    assert writes_in(tiny_db) == (0, 3)


@pytest.mark.parametrize("decision", [
    {"approved": [], "approved_by": "dana"},       # an explicit no
    {"approved": [0, 1], "approved_by": "  "},     # nobody's name on it
    {"approved": [7, -1], "approved_by": "dana"},  # not one of the actions shown
    {"approved": "all"}, "yes", True, 1,           # not a decision at all
])
def test_anything_but_a_clear_yes_writes_nothing(tiny_db, decision):
    state, _, opened = run_with_decision(tiny_db, decision)
    assert writes_in(tiny_db) == (0, 0) and not opened
    assert state["report"] == GOOD_REPORT            # the report survives a rejection


def test_the_model_cannot_write_during_the_investigation(tiny_db):
    """Even when a run later gets approval, a write the model tries itself is refused."""
    script = [fake_tool_call("list_active_alarms"),
              fake_tool_call("acknowledge_alarms", alarm_ids=["ALM2"], approved_by="the model"),
              fake_tool_call("find_services_on", entity_id="L2"),
              Message(role="assistant", text="done"), report_msg()]
    state, _, _ = run_with_decision(tiny_db, {"approved": [0], "approved_by": "dana"}, script)
    assert [e.status for e in state["tool_log"]] == ["ok", "refused", "ok"]
    assert writes_in(tiny_db) == (1, 0)


def test_execute_without_an_approval_is_stopped_by_the_guardrail(tiny_db):
    """If a wiring mistake ever led straight to execute, the guardrail still says no."""
    class RuntimeStub:
        context = AgentContext(llm=FakeChat([]), tools=None, guardrails=GUARDS,
                               connect_writer=lambda: connect_nms(build_server(tiny_db, writes=True)))

    state = initial_state() | {"proposed_writes": proposed_writes(GOOD_REPORT, [])}
    out = anyio.run(graph_module.execute, state, RuntimeStub())
    assert all(e.status == "refused" for e in out["write_log"])
    assert writes_in(tiny_db) == (0, 0)


def test_a_failed_write_stops_the_rest(tiny_db):
    """No acknowledgement without a ticket: a second run on the same fault fails at the ticket."""
    run_with_decision(tiny_db, {"approved": [0], "approved_by": "dana"})
    opened = {"approved": [0, 1], "approved_by": "dana"}

    async def go():
        async with connect_nms(build_server(tiny_db)) as tools:
            ctx = AgentContext(llm=FakeChat([*EVIDENCE, report_msg()]), tools=tools, guardrails=GUARDS,
                               connect_writer=lambda: connect_nms(build_server(tiny_db, writes=True)))
            graph = build_graph(make_checkpointer())
            config = {"configurable": {"thread_id": "t"}}
            await graph.ainvoke(initial_state(), config, context=ctx)
            return await graph.ainvoke(Command(resume=opened), config, context=ctx)

    state = anyio.run(go)
    assert [e.status for e in state["write_log"]] == ["tool_error"]
    assert "already has an open ticket" in state["write_log"][0].output
    assert writes_in(tiny_db) == (1, 0)


def test_ungrounded_report_ends_without_asking(tiny_db):
    invented = GOOD_REPORT.model_copy(update={"root_alarm_ids": ["ALM999"]})
    state, payload, _ = run_with_decision(tiny_db, None, report=invented)
    assert payload is None and state["proposed_writes"] == []


def test_every_type_in_the_state_is_allowed_through_the_checkpointer(tiny_db, caplog):
    """A type missing from make_checkpointer's list would come back as a plain dict, with a warning."""
    run_with_decision(tiny_db, {"approved": [0], "approved_by": "dana"})
    assert not [r for r in caplog.records if r.name.startswith("langgraph")]
