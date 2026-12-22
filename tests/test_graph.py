"""Tests for the LangGraph triage agent, with a scripted fake LLM.

The tools are real: an in-process MCP server over ``tiny_db`` (see conftest),
so these tests cover graph -> guardrails -> MCP -> SQL and back. Only the
model's decisions are scripted.

The guardrails here are stand-ins (``STAND_IN``): the real ones are yours to
write and have their own contract tests. The stand-ins do the least needed
to exercise the graph's wiring.
"""

from __future__ import annotations

import json

import anyio
import pytest

from fakes import GOOD_REPORT, STAND_IN, _budget, _validate, report_msg

from netops.agent.answer import TriageReport
from netops.agent.graph import AgentContext, Guardrails, build_graph, initial_state, run_triage
from netops.agent.guardrails import GuardrailViolation
from netops.agent.llm import FakeChat, Message, ToolCall, fake_tool_call
from netops.agent.nms_client import connect_nms
from netops.mcp_server import build_server


def triage(db, script, **ctx_kwargs):
    llm = FakeChat(script)

    async def go():
        async with connect_nms(build_server(db)) as tools:
            ctx = AgentContext(llm=llm, tools=tools, guardrails=STAND_IN, **ctx_kwargs)
            return await run_triage(ctx)

    return anyio.run(go), llm


def test_happy_path_plan_act_reflect_report(tiny_db):
    state, llm = triage(tiny_db, [
        fake_tool_call("list_active_alarms", severity_min="major"),          # plan
        fake_tool_call("find_services_on", entity_id="L2"),                  # reflect 1
        Message(role="assistant", text="Root cause: fibre cut on L2."),     # reflect 2: done
        report_msg(),                                                        # report
    ])
    assert state["report"] == GOOD_REPORT and state["report_valid"]
    assert state["tool_calls_made"] == 2
    assert [e.name for e in state["tool_log"]] == ["list_active_alarms", "find_services_on"]
    assert all(e.status == "ok" for e in state["tool_log"])
    assert state["ungrounded_ids"] == []                 # ALM3 appeared in a tool output
    assert state["usage"].input_tokens == 40             # 4 LLM calls x 10 fake tokens

    # The model was shown the tools on plan/reflect, and only the schema on report.
    assert {t.name for t in llm.requests[0]["tools"]} >= {"list_active_alarms", "get_link"}
    assert llm.requests[3]["tools"] == [] and llm.requests[3]["response_schema"] is TriageReport
    # The real tool result reached the model on the next turn.
    tool_msgs = [m for m in llm.requests[1]["messages"] if m.role == "tool"]
    assert json.loads(tool_msgs[0].text)["total"] == 3   # critical + 2 major in tiny_db


def test_graph_shape():
    graph = build_graph().get_graph()
    edges = {(e.source, e.target) for e in graph.edges}
    assert {("__start__", "plan"), ("plan", "act"), ("act", "reflect"), ("reflect", "act"),
            ("reflect", "report"), ("plan", "report"), ("report", "__end__"),
            ("report", "approval"), ("approval", "execute"), ("approval", "__end__"), ("execute", "__end__")} <= edges


def test_several_calls_in_one_turn_all_run_in_order(tiny_db):
    two_calls = Message(role="assistant", tool_calls=[
        ToolCall(id="a", name="get_link", args={"link_id": "L2"}),
        ToolCall(id="b", name="get_neighbors", args={"ne_id": "AGG1"}),
    ])
    state, _ = triage(tiny_db, [two_calls, Message(role="assistant", text="done"), report_msg()])
    assert [(e.call_id, e.status) for e in state["tool_log"]] == [("a", "ok"), ("b", "ok")]
    tool_msgs = [m for m in state["messages"] if m.role == "tool"]
    assert [m.tool_call_id for m in tool_msgs] == ["a", "b"]


def test_tool_error_goes_back_to_the_model(tiny_db):
    state, llm = triage(tiny_db, [fake_tool_call("get_link", link_id="L99"),
                                  Message(role="assistant", text="done"), report_msg()])
    [entry] = state["tool_log"]
    assert entry.status == "tool_error" and "No link with id 'L99'" in entry.output
    shown = [m for m in llm.requests[1]["messages"] if m.role == "tool"][0]
    assert shown.is_error and "L99" in shown.text


def test_guardrail_refusal_never_reaches_mcp_and_is_explained(tiny_db):
    state, llm = triage(tiny_db, [fake_tool_call("forbidden_tool"),
                                  Message(role="assistant", text="done"), report_msg()])
    [entry] = state["tool_log"]
    assert entry.status == "refused" and "guardrail" in entry.output
    assert state["tool_calls_made"] == 0   # a refused call does not use the budget


def test_write_tool_is_checked_by_the_approval_gate(tiny_db):
    """The graph asks the approval guardrail about every call, with this run's approvals."""
    seen = []

    def gate(name, approved):
        seen.append((name, frozenset(approved)))
        if name == "create_incident_ticket" and name not in approved:
            raise GuardrailViolation("needs approval")

    guards = Guardrails(budget_exhausted=_budget, validate_tool_args=_validate,
                        require_approval=gate, find_ungrounded_ids=lambda r, o: [])
    llm = FakeChat([fake_tool_call("create_incident_ticket", title="x"),
                    Message(role="assistant", text="done"), report_msg()])

    async def go():
        async with connect_nms(build_server(tiny_db)) as tools:
            return await run_triage(AgentContext(llm=llm, tools=tools, guardrails=guards))

    state = anyio.run(go)
    assert seen == [("create_incident_ticket", frozenset())]
    assert state["tool_log"][0].status == "refused"


def test_budget_stops_the_loop_and_forces_needs_human(tiny_db):
    loop_forever = [fake_tool_call("list_active_alarms")] * 3
    state, llm = triage(tiny_db, [*loop_forever, report_msg()], max_tool_calls=3)
    assert state["tool_calls_made"] == 3
    assert state["stop_reason"] == "3 of 3 tool calls used"
    assert state["report"].needs_human is True          # forced, although the model said False
    assert "stopped early" in llm.requests[-1]["messages"][-1].text


def test_calls_beyond_the_budget_in_one_turn_are_refused(tiny_db):
    many = Message(role="assistant", tool_calls=[
        ToolCall(id=f"c{i}", name="get_link", args={"link_id": "L1"}) for i in range(3)])
    state, _ = triage(tiny_db, [many, report_msg()], max_tool_calls=2)
    assert [e.status for e in state["tool_log"]] == ["ok", "ok", "refused"]
    assert len([m for m in state["messages"] if m.role == "tool"]) == 3   # every call answered


NO_TOOLS = Message(role="assistant", text="* Plan: list the alarms, then check topology.")


def test_plan_without_tool_calls_is_nudged_to_call_a_tool(tiny_db):
    """Seen live: a model wrote only the plan, and the run reported with no evidence."""
    state, llm = triage(tiny_db, [NO_TOOLS, fake_tool_call("list_active_alarms"),
                                  Message(role="assistant", text="done"), report_msg()])
    assert llm.requests[0]["require_tool_call"] is False
    assert llm.requests[1]["require_tool_call"] is True              # the retry forces a tool call
    assert "called no tools" in llm.requests[1]["messages"][-1].text
    assert [e.name for e in state["tool_log"]] == ["list_active_alarms"]
    assert state["report"] == GOOD_REPORT


def test_a_run_without_evidence_always_needs_a_human(tiny_db):
    """If even the nudge yields no tool call, the report goes out flagged, whatever the model says."""
    state, llm = triage(tiny_db, [NO_TOOLS, NO_TOOLS, report_msg()])
    assert state["tool_calls_made"] == 0 and len(llm.requests) == 3
    assert state["report"].needs_human is True                     # GOOD_REPORT said False


def test_invalid_report_is_retried_once(tiny_db):
    state, llm = triage(tiny_db, [fake_tool_call("list_active_alarms"),
                                  Message(role="assistant", text="done"),
                                  Message(role="assistant", text='{"root_causes": "oops"}'),
                                  report_msg()])
    assert state["report"] == GOOD_REPORT and state["report_valid"]
    assert "did not match the schema" in llm.requests[-1]["messages"][-1].text


def test_two_invalid_reports_give_a_placeholder_that_needs_a_human(tiny_db):
    state, _ = triage(tiny_db, [fake_tool_call("list_active_alarms"),
                                Message(role="assistant", text="done"),
                                Message(role="assistant", text="not json"),
                                Message(role="assistant", text="still not json")])
    assert state["report_valid"] is False
    assert state["report"].needs_human and state["report"].root_causes == []


def test_ungrounded_ids_are_recorded(tiny_db):
    invented = GOOD_REPORT.model_copy(update={"root_alarm_ids": ["ALM999"]})
    state, _ = triage(tiny_db, [fake_tool_call("list_active_alarms"),
                                Message(role="assistant", text="done"), report_msg(invented)])
    assert state["ungrounded_ids"] == ["ALM999"]
    assert state["report"].needs_human is True   # an invented ID means a human must check


def test_initial_state_is_empty():
    s = initial_state("q")
    assert s["question"] == "q" and s["messages"] == [] and s["tool_calls_made"] == 0


@pytest.mark.parametrize("node", ["plan", "act", "reflect", "report", "approval", "execute"])
def test_every_node_is_registered(node):
    assert node in build_graph().get_graph().nodes
