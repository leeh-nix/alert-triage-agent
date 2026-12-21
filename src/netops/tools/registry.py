"""The list of read tools, in one place.

The MCP server registers everything here, and Day 3's agent guardrails can
look up a tool's input model by name to validate arguments.
"""

from __future__ import annotations

import inspect
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from netops.tools import schemas as s
from netops.tools.alarms import get_alarm_history, list_active_alarms
from netops.tools.inventory import get_network_element
from netops.tools.kpis import get_kpi_series
from netops.tools.runbooks import search_runbooks
from netops.tools.services import find_services_on, get_service_path
from netops.tools.topology import get_link, get_neighbors


@dataclass(frozen=True)
class ToolSpec:
    name: str
    fn: Callable[[sqlite3.Connection, Any], BaseModel]
    input_model: type[s.ToolInput]
    output_model: type[BaseModel]

    @property
    def description(self) -> str:
        """The function's docstring: one place to write what the tool is for."""
        return inspect.getdoc(self.fn) or self.name


READ_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("list_active_alarms", list_active_alarms, s.ListActiveAlarmsInput, s.AlarmList),
    ToolSpec("get_alarm_history", get_alarm_history, s.GetAlarmHistoryInput, s.AlarmHistory),
    ToolSpec("get_network_element", get_network_element, s.GetNetworkElementInput, s.NetworkElementDetail),
    ToolSpec("get_neighbors", get_neighbors, s.GetNeighborsInput, s.NeighborList),
    ToolSpec("get_link", get_link, s.GetLinkInput, s.LinkDetail),
    ToolSpec("find_services_on", find_services_on, s.FindServicesOnInput, s.ServicesOnEntity),
    ToolSpec("get_service_path", get_service_path, s.GetServicePathInput, s.ServicePath),
    ToolSpec("get_kpi_series", get_kpi_series, s.GetKpiSeriesInput, s.KpiSeries),
    ToolSpec("search_runbooks", search_runbooks, s.SearchRunbooksInput, s.RunbookResults),
)

TOOLS_BY_NAME = {t.name: t for t in READ_TOOLS}
