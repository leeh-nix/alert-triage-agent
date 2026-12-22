"""The triage agent as a LangGraph state machine (docs/PLAN.md §8).

    START -> plan -> act -> reflect -> report -> END
                      ^        |
                      +--------+   (reflect asks for more tools)

* ``plan``    : the model reads the question, writes a short plan and asks
                for the first tools.
* ``act``     : run every tool call the model asked for, each through the
                guardrails, then over MCP. Results go back into the messages.
* ``reflect`` : check the budget; if it is left, show the model the evidence
                and let it either ask for more tools (back to ``act``) or say
                it is done (on to ``report``).
* ``report``  : ask for a ``TriageReport`` as JSON (no tools), validate it with
                Pydantic, retry once on failure, then run the groundedness check.

Day 4 adds ``approval`` and ``execute`` after ``report`` for write actions.

Why an explicit graph instead of a prebuilt ReAct loop: every step is a named
function we can unit test with a fake LLM, the step budget and the guardrails
sit at fixed places, and the flow is easy to draw and explain.

Dependencies (LLM, MCP tools, guardrails, budget) are passed as the run's
**context** (LangGraph's ``context_schema``), not stored in the state: the state
holds only data, so it stays printable and could be checkpointed.
"""

from __future__ import annotations

import json
import operator
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, Field, ValidationError

from netops.agent import guardrails as real_guardrails
from netops.agent import prompts
from netops.agent.answer import TriageReport
from netops.agent.llm import ChatModel, Message, Usage
from netops.agent.nms_client import NmsTools

DEFAULT_MAX_TOOL_CALLS = 12
DEFAULT_TIMEOUT_S = 300.0


# --- Context: what a run needs, but is not data --------------------------------------


@dataclass(frozen=True)
class Guardrails:
    """The four guardrail functions, bundled so tests can swap them.

    Production uses ``agent/guardrails.py`` (the defaults). Graph tests pass
    simple stand-ins so they test the graph, not the guardrails, which have
    their own contract tests.
    """

    budget_exhausted: Callable[..., str | None] = real_guardrails.budget_exhausted
    validate_tool_args: Callable[[str, dict[str, Any]], dict[str, Any]] = real_guardrails.validate_tool_args
    require_approval: Callable[..., None] = real_guardrails.require_approval
    find_ungrounded_ids: Callable[..., list[str]] = real_guardrails.find_ungrounded_ids


@dataclass(frozen=True)
class AgentContext:
    llm: ChatModel
    tools: NmsTools
    guardrails: Guardrails = field(default_factory=Guardrails)
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    timeout_s: float = DEFAULT_TIMEOUT_S
    approved_tools: frozenset[str] = frozenset()  # filled by the Day 4 approval node


# --- State: the data of one run --------------------------------------------------------


class ToolLogEntry(BaseModel):
    """One tool call, as run (or refused). The basis for logs and metrics."""

    call_id: str
    name: str
    args: dict[str, Any]
    status: Literal["ok", "tool_error", "refused"]
    output: str
    latency_ms: float = 0.0


class TriageState(TypedDict, total=False):
    question: str
    # ``Annotated[..., operator.add]`` is a LangGraph reducer: a node returns
    # only its *new* messages and LangGraph appends them to the list.
    messages: Annotated[list[Message], operator.add]
    tool_log: Annotated[list[ToolLogEntry], operator.add]
    tool_calls_made: int
    started_at: float           # time.time() when the run began
    usage: Usage                # tokens, summed over every LLM call
    stop_reason: str | None     # set when the budget ran out
    report: TriageReport | None
    report_valid: bool          # False if we fell back to a placeholder report
    ungrounded_ids: list[str]


def initial_state(question: str = prompts.DEFAULT_QUESTION) -> TriageState:
    return TriageState(question=question, messages=[], tool_log=[], tool_calls_made=0,
                       started_at=time.time(), usage=Usage(), stop_reason=None, report=None)


# --- Nodes ------------------------------------------------------------------------------


async def plan(state: TriageState, runtime: Runtime[AgentContext]) -> dict:
    ctx = runtime.context
    tools = await ctx.tools.declarations()
    question = Message(role="user", text=prompts.PLAN.format(question=state["question"]))
    response = await ctx.llm.generate(system=prompts.SYSTEM, messages=[question], tools=tools)
    new = [question, response.message]
    usage = state["usage"] + response.usage

    if not response.message.tool_calls:
        # A triage with no evidence is a guess. Models sometimes stop after
        # writing the plan, so ask once more, this time requiring a tool call
        # (Gemini's function-calling mode ANY).
        nudge = Message(role="user", text=prompts.PLAN_NUDGE)
        retry = await ctx.llm.generate(system=prompts.SYSTEM, messages=[*new, nudge], tools=tools,
                                       require_tool_call=True)
        new += [nudge, retry.message]
        usage = usage + retry.usage
    return {"messages": new, "usage": usage}


async def act(state: TriageState, runtime: Runtime[AgentContext]) -> dict:
    """Run the tool calls in the model's last message, in order."""
    ctx = runtime.context
    g = ctx.guardrails
    made = state["tool_calls_made"]
    results: list[Message] = []
    log: list[ToolLogEntry] = []

    for call in state["messages"][-1].tool_calls:
        # Every call gets a result message, even a refused one: the model
        # must see an answer to each call it made (Gemini requires it too).
        status: Literal["ok", "tool_error", "refused"]
        started = time.perf_counter()
        if made >= ctx.max_tool_calls:
            status, output = "refused", "Refused: the tool-call budget is used up. Write your conclusion."
        else:
            try:
                g.require_approval(call.name, ctx.approved_tools)
                args = g.validate_tool_args(call.name, call.args)
            except real_guardrails.GuardrailViolation as exc:
                status, output = "refused", f"Refused by guardrail: {exc}"
            else:
                made += 1
                result = await ctx.tools.call(call.name, args)
                status, output = ("tool_error" if result.is_error else "ok"), result.text
        log.append(ToolLogEntry(call_id=call.id, name=call.name, args=call.args, status=status,
                                output=output, latency_ms=(time.perf_counter() - started) * 1000))
        results.append(Message(role="tool", tool_call_id=call.id, tool_name=call.name, text=output,
                               is_error=status != "ok"))

    return {"messages": results, "tool_log": log, "tool_calls_made": made}


async def reflect(state: TriageState, runtime: Runtime[AgentContext]) -> dict:
    ctx = runtime.context
    reason = ctx.guardrails.budget_exhausted(
        state["tool_calls_made"], time.time() - state["started_at"],
        max_tool_calls=ctx.max_tool_calls, timeout_s=ctx.timeout_s)
    if reason is not None:
        return {"stop_reason": reason}

    system = prompts.SYSTEM + prompts.REFLECT.format(used=state["tool_calls_made"], budget=ctx.max_tool_calls)
    response = await ctx.llm.generate(system=system, messages=state["messages"],
                                      tools=await ctx.tools.declarations())
    return {"messages": [response.message], "usage": state["usage"] + response.usage}


async def report(state: TriageState, runtime: Runtime[AgentContext]) -> dict:
    ctx = runtime.context
    stop_note = (f"The investigation was stopped early ({state['stop_reason']}), so set needs_human to true. "
                 if state.get("stop_reason") else "")
    messages = [*state["messages"], Message(role="user", text=prompts.REPORT.format(stop_note=stop_note))]
    usage = state["usage"]
    parsed: TriageReport | None = None
    error = ""

    for _attempt in range(2):  # the first try plus one retry (PLAN §8)
        response = await ctx.llm.generate(system=prompts.SYSTEM, messages=messages,
                                          response_schema=TriageReport)
        usage = usage + response.usage
        try:
            parsed = TriageReport.model_validate_json(response.message.text)
            break
        except ValidationError as exc:
            error = _short_errors(exc)
            messages = [*messages, response.message,
                        Message(role="user", text=prompts.REPORT_RETRY.format(error=error))]

    valid = parsed is not None
    if parsed is None:
        parsed = TriageReport(root_causes=[], root_alarm_ids=[], symptom_alarm_ids=[], impacted_services=[],
                              evidence=[f"The model's report failed validation twice: {error}"],
                              needs_human=True)
    tool_outputs = [e.output for e in state["tool_log"] if e.status == "ok"]
    ungrounded = ctx.guardrails.find_ungrounded_ids(parsed, tool_outputs)

    # The model's own needs_human is not trusted when the run itself shows the
    # report is weak: the budget ran out, no tool call succeeded, or the
    # report cites IDs that no tool returned.
    if state.get("stop_reason") or not tool_outputs or ungrounded:
        parsed = parsed.model_copy(update={"needs_human": True})
    return {"report": parsed, "report_valid": valid, "usage": usage, "ungrounded_ids": ungrounded}


def _short_errors(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'body'}: {e['msg']}" for e in exc.errors()[:5])


# --- Routing ----------------------------------------------------------------------------


def route_after_model(state: TriageState) -> Literal["act", "report"]:
    """After ``plan`` or ``reflect``: tool calls go to ``act``; anything else means done."""
    if state.get("stop_reason"):
        return "report"
    last = state["messages"][-1]
    return "act" if last.role == "assistant" and last.tool_calls else "report"


def build_graph():
    graph = StateGraph(TriageState, context_schema=AgentContext)
    graph.add_node("plan", plan)
    graph.add_node("act", act)
    graph.add_node("reflect", reflect)
    graph.add_node("report", report)

    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", route_after_model, ["act", "report"])
    graph.add_edge("act", "reflect")
    graph.add_conditional_edges("reflect", route_after_model, ["act", "report"])
    graph.add_edge("report", END)
    return graph.compile()


async def run_triage(ctx: AgentContext, question: str = prompts.DEFAULT_QUESTION) -> TriageState:
    """Run one triage to the end and return the final state."""
    return await build_graph().ainvoke(initial_state(question), context=ctx)


def report_json(state: TriageState) -> str:
    report = state.get("report")
    return report.model_dump_json(indent=2) if report else json.dumps(None)
