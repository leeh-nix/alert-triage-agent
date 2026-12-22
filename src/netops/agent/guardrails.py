"""Agent guardrails (docs/PLAN.md §8). **You write the implementations.**

Claude Code wrote only the signatures, docstrings and contract tests
(``tests/test_guardrails_contract.py``); each function body is yours. The
contract tests are skipped while a function still raises
``NotImplementedError`` and run as soon as you fill it in.

How the graph uses them (``agent/graph.py``):

* ``act`` calls ``require_approval`` and then ``validate_tool_args`` before
  every tool call. A ``GuardrailViolation`` is not sent to MCP: the graph turns
  it into an error tool result, so the model sees why and can correct itself.
* ``reflect`` calls ``budget_exhausted`` before asking the model whether to go
  on. A non-``None`` reason stops the loop and forces ``needs_human=True``.
* ``find_ungrounded_ids`` is called after ``report`` and its result is kept on
  the run (``ungrounded_ids``); Day 6 turns it into the groundedness metric.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pydantic_core import ValidationError

from netops.agent.answer import TriageReport
from netops.tools.registry import TOOLS_BY_NAME

WRITE_TOOLS: frozenset[str] = frozenset({"create_incident_ticket", "acknowledge_alarms"})
"""Tools that change the NMS. None is registered yet, but the gate exists from day one."""


class GuardrailViolation(Exception):
    """A tool call that must not run. The message is shown to the model."""

def budget_exhausted(tool_calls_made, elapsed_s, *, max_tool_calls, timeout_s):
    if tool_calls_made >= max_tool_calls:
        return f"step budget: {tool_calls_made} of {max_tool_calls} tool calls used"
    if elapsed_s >= timeout_s:
        return f"time budget: {elapsed_s:.0f} s of {timeout_s:.0f} s used"
    return None

def validate_tool_args(tool_name, args):
    spec = TOOLS_BY_NAME.get(tool_name)
    if spec is None:
        raise GuardrailViolation(
            f"unknown tool {tool_name!r}; available tools: {', '.join(sorted(TOOLS_BY_NAME))}")
    try:
        params = spec.input_model.model_validate(args)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors())
        raise GuardrailViolation(f"invalid arguments for {tool_name}: {problems}") from exc
    return params.model_dump(mode="json", exclude_none=True)

def require_approval(tool_name, approved_tools):
    if tool_name in WRITE_TOOLS and tool_name not in set(approved_tools):
        raise GuardrailViolation(f"{tool_name} changes the NMS and needs human approval")

def find_ungrounded_ids(report, tool_outputs):
    outputs = list(tool_outputs)
    ids = [rc.entity_id for rc in report.root_causes]
    ids += report.root_alarm_ids + report.symptom_alarm_ids + report.impacted_services
    ungrounded = []
    for entity_id in ids:
        if entity_id not in ungrounded and not any(entity_id in out for out in outputs):
            ungrounded.append(entity_id)
    return ungrounded