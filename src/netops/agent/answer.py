"""The agent's final answer: ``TriageReport`` (docs/PLAN.md §8).

The report is the contract between the agent and everything downstream: the
CLI prints it, ``actions.py`` turns it into write actions for approval, and the evaluator
scores ``root_causes`` and ``impacted_services`` against ground truth. The
field names match the ground-truth file (``sim/scenarios.ScenarioTruth``), so
scoring is a direct comparison.

The same model is sent to Gemini as the response JSON Schema, so the field
descriptions below are also instructions to the model.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class RootCause(BaseModel):
    entity_type: Literal["network_element", "port", "link", "service"] = Field(
        description="What kind of entity failed. A fibre cut is a 'link'; a dead node is a 'network_element'.")
    entity_id: str = Field(description="ID exactly as the tools returned it, e.g. 'L055' or 'AGG301'.")
    fault_type: str = Field(
        description="One of the known fault types, e.g. 'fibre_cut' or 'congestion'.")
    confidence: float = Field(ge=0.0, le=1.0, description="0 to 1.")


class TriageReport(BaseModel):
    root_causes: list[RootCause] = Field(description="Usually one. Empty only if no fault was found.")
    root_alarm_ids: list[str] = Field(description="Alarms raised directly by the root cause.")
    symptom_alarm_ids: list[str] = Field(description="Alarms that are consequences of the root cause.")
    impacted_services: list[str] = Field(description="IDs of services the fault affects: down, flapping or degraded.")
    evidence: list[str] = Field(
        description="Short statements, each citing the alarm, KPI or tool output IDs it rests on.")
    runbook_steps: list[str] = Field(default_factory=list, description="Steps with their runbook source.")
    proposed_actions: list[str] = Field(
        default_factory=list, description="What an engineer should do next. Nothing is executed without approval.")
    needs_human: bool = Field(description="True if the evidence is incomplete or the agent is unsure.")

