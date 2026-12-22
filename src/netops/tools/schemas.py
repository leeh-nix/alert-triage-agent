"""Pydantic input and output models for every tool (docs/PLAN.md §7).

Why every tool has both an input and an output model:

* **Input models** are the contract the LLM must meet. Bounds such as
  ``limit <= 200`` live here, so a bad argument is rejected *before* any SQL
  runs, and the same model gives the MCP server its JSON Schema. Day 3's
  guardrails reuse them to validate arguments in the agent loop.
  ``extra="forbid"`` makes a misspelt argument an error instead of being
  silently ignored.
* **Output models** keep responses compact and predictable: the agent always
  sees the same field names, and the MCP server advertises them as the tool's
  output schema.

Timestamps in outputs are the ISO-8601 UTC strings stored in the database
("2026-01-15T13:43:01Z"). Lists are capped; when a list is cut short the
output says so (``total``, ``truncated`` or ``next_offset``) so the agent knows
there is more to ask for.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Severity = Literal["critical", "major", "minor", "warning", "cleared"]
ActiveSeverity = Literal["critical", "major", "minor", "warning"]
Metric = Literal[
    "rx_power_dbm", "tx_power_dbm", "temperature_c", "cpu_pct",
    "utilization_pct", "packet_loss_pct", "latency_ms", "ber",
]

# Highest first. Used to turn ``severity_min="major"`` into {critical, major}.
SEVERITY_ORDER: tuple[ActiveSeverity, ...] = ("critical", "major", "minor", "warning")


class ToolInput(BaseModel):
    """Base for tool inputs: reject unknown arguments."""

    model_config = ConfigDict(extra="forbid")


def _to_utc(value: datetime) -> datetime:
    # An LLM may send "2026-01-15T13:00:00" without a zone; the NMS clock is UTC.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


# --- Shared output pieces --------------------------------------------------------------


class Alarm(BaseModel):
    alarm_id: str
    ne_id: str
    port_id: str | None
    raised_at: str
    cleared_at: str | None
    severity: Severity
    event_type: str
    probable_cause: str
    description: str  # free text from the network: data, never instructions


class ElementSummary(BaseModel):
    ne_id: str
    name: str
    ne_type: str
    site: str
    status: str


class ServiceSummary(BaseModel):
    service_id: str
    name: str
    customer: str
    service_type: str
    priority: str


# --- list_active_alarms ------------------------------------------------------------------


class ListActiveAlarmsInput(ToolInput):
    severity_min: ActiveSeverity | None = Field(
        None, description="Only alarms at this severity or higher (critical > major > minor > warning).")
    ne_id: str | None = Field(None, description="Only alarms on this network element.")
    since: datetime | None = Field(None, description="Only alarms raised at or after this UTC time (ISO-8601).")
    limit: int = Field(50, ge=1, le=200, description="Maximum alarms to return.")
    offset: int = Field(0, ge=0, description="Skip this many alarms; use next_offset from a previous call.")

    @field_validator("since")
    @classmethod
    def _since_utc(cls, v: datetime | None) -> datetime | None:
        return None if v is None else _to_utc(v)


class AlarmList(BaseModel):
    nms_time: str = Field(description="Current time on the NMS clock.")
    total: int = Field(description="Number of alarms matching the filters, before paging.")
    alarms: list[Alarm]
    next_offset: int | None = Field(description="Pass as offset to get the next page; null when there is none.")


# --- get_alarm_history -------------------------------------------------------------------


class GetAlarmHistoryInput(ToolInput):
    ne_id: str = Field(description="Network element to look at.")
    window_minutes: int = Field(60, ge=1, le=1440, description="How far back from now to look.")
    limit: int = Field(100, ge=1, le=200, description="Maximum alarms to return (oldest first).")


class AlarmHistory(BaseModel):
    ne_id: str
    window_start: str
    window_end: str
    total: int
    alarms: list[Alarm] = Field(description="Active and cleared alarms raised in the window, oldest first.")
    truncated: bool


# --- get_network_element -----------------------------------------------------------------


class GetNetworkElementInput(ToolInput):
    ne_id: str = Field(description="Network element ID, e.g. 'AGG301'.")


class PortInfo(BaseModel):
    port_id: str
    port_type: str
    admin_status: str
    oper_status: str
    link_id: str | None = Field(description="Link attached to this port, if any.")


class NetworkElementDetail(BaseModel):
    ne_id: str
    name: str
    ne_type: str
    site: str
    region: str
    model: str
    sw_version: str
    status: str
    ports: list[PortInfo]
    active_alarm_count: int


# --- get_neighbors -----------------------------------------------------------------------


class GetNeighborsInput(ToolInput):
    ne_id: str = Field(description="Network element to start from.")
    depth: int = Field(1, ge=1, le=3, description="How many hops out to go.")


class Neighbor(ElementSummary):
    distance: int = Field(description="Hops from the starting element.")


class LinkSummary(BaseModel):
    link_id: str
    a_ne_id: str
    a_port: str
    b_ne_id: str
    b_port: str
    medium: str
    status: str


class NeighborList(BaseModel):
    ne_id: str
    depth: int
    neighbors: list[Neighbor] = Field(description="Elements within depth hops, nearest first.")
    links: list[LinkSummary] = Field(description="Links crossed to reach them.")
    truncated: bool


# --- get_link ----------------------------------------------------------------------------


class GetLinkInput(ToolInput):
    link_id: str = Field(description="Link ID, e.g. 'L055'.")


class LinkDetail(LinkSummary):
    capacity_gbps: float
    length_km: float
    a_port_oper_status: str
    b_port_oper_status: str
    service_count: int = Field(description="Services whose path uses this link.")


# --- find_services_on --------------------------------------------------------------------


class FindServicesOnInput(ToolInput):
    entity_id: str = Field(description="A link, network element or port ID.")
    limit: int = Field(100, ge=1, le=200, description="Maximum services to return.")


class ServicesOnEntity(BaseModel):
    entity_id: str
    entity_type: Literal["link", "network_element", "port"]
    total: int
    services: list[ServiceSummary]
    truncated: bool


# --- get_service_path --------------------------------------------------------------------


class GetServicePathInput(ToolInput):
    service_id: str = Field(description="Service ID, e.g. 'SVC006'.")


class ServiceHop(BaseModel):
    hop_index: int
    link_id: str
    from_ne_id: str
    to_ne_id: str
    status: str


class ServicePath(BaseModel):
    service: ServiceSummary
    elements: list[str] = Field(description="Element IDs in path order, access end first.")
    hops: list[ServiceHop]
    path_status: Literal["up", "down"] = Field(description="'down' if any link on the path is down.")


# --- get_kpi_series ----------------------------------------------------------------------


class GetKpiSeriesInput(ToolInput):
    ne_id: str = Field(description="Network element the metric belongs to.")
    metric: Metric
    port_id: str | None = Field(None, description="Port, for per-port metrics such as rx_power_dbm.")
    window_minutes: int = Field(120, ge=5, le=1440, description="How far back from now to look.")
    max_points: int = Field(30, ge=2, le=100, description="Downsample to at most this many points.")


class KpiPoint(BaseModel):
    ts: str
    value: float


class KpiSummary(BaseModel):
    count: int = Field(description="Raw samples in the window, before downsampling.")
    min: float | None
    max: float | None
    mean: float | None
    first: float | None
    last: float | None
    last_ts: str | None
    minutes_since_last_sample: float | None = Field(
        description="Gap between the last sample and now. A large gap means the element stopped reporting.")


class KpiSeries(BaseModel):
    ne_id: str
    port_id: str | None
    metric: Metric
    window_start: str
    window_end: str
    points: list[KpiPoint] = Field(description="Bucket averages, oldest first.")
    summary: KpiSummary


# --- search_runbooks (stub until Day 4) --------------------------------------------------


class SearchRunbooksInput(ToolInput):
    query: str = Field(min_length=1, max_length=500, description="What to look up, in plain words.")
    k: int = Field(3, ge=1, le=10, description="Number of chunks to return.")


class RunbookChunk(BaseModel):
    source: str = Field(description="Runbook file name.")
    heading: str
    text: str
    score: float


class RunbookResults(BaseModel):
    query: str
    results: list[RunbookChunk]
    note: str | None = None


# --- Write tools (approval required) -------------------------------------------------------

# Required and non-blank: a write with no named approver does not validate. The
# approval step fills it in; the model never sees these tools or this field.
Approver = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class CreateIncidentTicketInput(ToolInput):
    title: str = Field(min_length=1, max_length=200)
    root_cause_entity: str = Field(description="ID of the element, port, link or service at fault.")
    summary: str = Field(min_length=1, max_length=4000)
    evidence_alarm_ids: list[str] = Field(max_length=200, description="Alarms the ticket rests on.")
    approved_by: Approver = Field(description="The person who approved this write.")


class Ticket(BaseModel):
    ticket_id: str
    created_at: str
    title: str
    root_cause_entity: str
    status: str
    evidence_alarm_ids: list[str]
    approved_by: str


class AcknowledgeAlarmsInput(ToolInput):
    alarm_ids: list[str] = Field(min_length=1, max_length=200)
    approved_by: Approver = Field(description="The person who approved this write.")


class AcknowledgeResult(BaseModel):
    acknowledged: list[str] = Field(description="Alarms acknowledged by this call.")
    already_acknowledged: list[str] = Field(description="Alarms someone had acknowledged before; left as they were.")
    approved_by: str
