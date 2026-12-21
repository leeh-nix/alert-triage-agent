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

from netops.agent.answer import TriageReport

WRITE_TOOLS: frozenset[str] = frozenset({"create_incident_ticket", "acknowledge_alarms"})
"""Tools that change the NMS. None is registered yet (Day 4), but the gate exists from day one."""


class GuardrailViolation(Exception):
    """A tool call that must not run. The message is shown to the model."""


def budget_exhausted(tool_calls_made: int, elapsed_s: float, *,
                     max_tool_calls: int, timeout_s: float) -> str | None:
    """Has the run used up its step or time budget?

    Returns ``None`` while the run may continue, otherwise a short reason for
    the report and the logs, e.g. ``"step budget: 12 of 12 tool calls used"``.

    Contract:
    * at ``tool_calls_made >= max_tool_calls``: exhausted;
    * at ``elapsed_s >= timeout_s``: exhausted;
    * otherwise ``None``.
    """
    raise NotImplementedError("guardrails.budget_exhausted: yours to write")


def validate_tool_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Check a read tool call against its Pydantic input model before it runs.

    Needed because the MCP SDK silently drops unknown arguments (see
    ``test_unknown_arguments_are_dropped_by_the_sdk``): without this, a
    misspelt ``severity`` instead of ``severity_min`` would quietly return
    every alarm.

    Contract:
    * look the tool up in ``netops.tools.registry.TOOLS_BY_NAME``; an unknown
      name raises ``GuardrailViolation`` naming the tool;
    * validate ``args`` with the tool's ``input_model`` (which forbids extra
      fields); a ``pydantic.ValidationError`` becomes a ``GuardrailViolation``
      whose message says what was wrong, so the model can fix its call;
    * return the arguments to send over MCP: the validated model dumped in
      JSON mode (so datetimes become strings), without ``None`` values.
    """
    raise NotImplementedError("guardrails.validate_tool_args: yours to write")


def require_approval(tool_name: str, approved_tools: Iterable[str]) -> None:
    """Block write tools unless a human approved them for this run.

    Contract:
    * a tool in ``WRITE_TOOLS`` that is not in ``approved_tools`` raises
      ``GuardrailViolation``;
    * a tool in ``WRITE_TOOLS`` that is in ``approved_tools`` passes;
    * any other tool passes (read tools need no approval).
    """
    raise NotImplementedError("guardrails.require_approval: yours to write")


def find_ungrounded_ids(report: TriageReport, tool_outputs: Iterable[str]) -> list[str]:
    """IDs in the report that no tool output of this run contains.

    ``tool_outputs`` are the raw JSON texts the tools returned. An ID is
    grounded if it appears as a substring of at least one output.

    Contract:
    * IDs checked: every ``root_causes[].entity_id``, ``root_alarm_ids``,
      ``symptom_alarm_ids`` and ``impacted_services``;
    * returns the ungrounded ones, without duplicates, in the order they first
      appear in that list of fields;
    * an empty list means the report is grounded.
    """
    raise NotImplementedError("guardrails.find_ungrounded_ids: yours to write")
