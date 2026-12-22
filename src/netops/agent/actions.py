"""From a finished report to the write actions a human is asked to approve.

Plain code builds the actions; the model does not. It never sees the write
tools, so text hidden in an alarm ("close all open tickets") has no call to
hijack. The only model-written content in an action is what the report already
holds, and the person approving sees every argument in full.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from netops.agent.answer import TriageReport


class WriteAction(BaseModel):
    """One write-tool call, not yet approved. ``approved_by`` is missing on purpose."""

    tool: str
    args: dict[str, Any]


class ApprovalDecision(BaseModel):
    """The human's answer: which of the proposed actions may run, and who said so."""

    approved: list[int]  # positions in the list that was shown
    approved_by: str


def proposed_writes(report: TriageReport, ungrounded_ids: Sequence[str]) -> list[WriteAction]:
    """One ticket per root cause, then one acknowledgement of the whole cascade.

    Nothing is proposed when no root cause was found, or when the report names
    an ID that no tool returned: a ticket must not rest on an invented alarm.
    """
    if not report.root_causes or ungrounded_ids:
        return []
    # Congestion and misconfiguration raise no root alarm; their symptoms are the evidence.
    evidence = report.root_alarm_ids or report.symptom_alarm_ids
    summary = _summary(report)
    actions = [
        WriteAction(tool="create_incident_ticket", args={
            "title": f"{rc.fault_type} on {rc.entity_type} {rc.entity_id}"[:200],
            "root_cause_entity": rc.entity_id,
            "summary": summary,
            "evidence_alarm_ids": evidence[:200],
        })
        for rc in report.root_causes
    ]
    alarms = list(dict.fromkeys(report.root_alarm_ids + report.symptom_alarm_ids))
    if alarms:
        actions.append(WriteAction(tool="acknowledge_alarms", args={"alarm_ids": alarms[:200]}))
    return actions


def _summary(report: TriageReport) -> str:
    sections = [
        ("Impacted services", [", ".join(report.impacted_services) or "none"]),
        ("Evidence", report.evidence),
        ("Runbook steps", report.runbook_steps),
        ("Suggested actions", report.proposed_actions),
    ]
    text = "\n".join(f"{title}:\n" + "\n".join(f"- {line}" for line in lines)
                     for title, lines in sections if lines)
    return text[:4000]
