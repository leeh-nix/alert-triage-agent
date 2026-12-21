import pytest

from conftest import NOW
from netops.tools.errors import NotFoundError, ToolInputError
from netops.tools.kpis import get_kpi_series
from netops.tools.runbooks import search_runbooks
from netops.tools.schemas import (
    FindServicesOnInput,
    GetKpiSeriesInput,
    GetServicePathInput,
    SearchRunbooksInput,
)
from netops.tools.services import find_services_on, get_service_path


def svc_ids(out):
    return [s.service_id for s in out.services]


@pytest.mark.parametrize("entity, kind, expected", [
    ("L1", "link", ["SVC1", "SVC2"]),
    ("L2", "link", ["SVC1"]),
    ("OLT1-P1", "port", ["SVC1"]),
    ("AGG1-P9", "port", []),            # spare port, no link
    ("AGG1", "network_element", ["SVC1", "SVC2"]),
    ("GNB1", "network_element", ["SVC2"]),
])
def test_find_services_on_each_entity_type(ro, entity, kind, expected):
    out = find_services_on(ro, FindServicesOnInput(entity_id=entity))
    assert out.entity_type == kind and svc_ids(out) == expected and out.total == len(expected)


def test_find_services_on_truncation(ro):
    out = find_services_on(ro, FindServicesOnInput(entity_id="L1", limit=1))
    assert svc_ids(out) == ["SVC1"] and out.total == 2 and out.truncated


def test_find_services_on_unknown(ro):
    with pytest.raises(NotFoundError):
        find_services_on(ro, FindServicesOnInput(entity_id="X1"))


def test_service_path_is_oriented_access_to_core(ro):
    out = get_service_path(ro, GetServicePathInput(service_id="SVC1"))
    assert out.elements == ["ONT1", "OLT1", "AGG1", "CR1"]
    # L3 is stored OLT1->ONT1, but the service runs ONT1->OLT1.
    assert (out.hops[0].from_ne_id, out.hops[0].to_ne_id) == ("ONT1", "OLT1")
    assert [h.status for h in out.hops] == ["up", "down", "up"]
    assert out.path_status == "down" and out.service.priority == "gold"


def test_service_path_up(ro):
    out = get_service_path(ro, GetServicePathInput(service_id="SVC2"))
    assert out.elements == ["GNB1", "AGG1", "CR1"] and out.path_status == "up"


def test_service_path_unknown(ro):
    with pytest.raises(NotFoundError, match="service"):
        get_service_path(ro, GetServicePathInput(service_id="SVC9"))


def test_kpi_series_port_metric_shows_drop(ro):
    out = get_kpi_series(ro, GetKpiSeriesInput(ne_id="AGG1", port_id="AGG1-P2", metric="rx_power_dbm",
                                               window_minutes=60))
    assert out.window_end == NOW and out.summary.count == 13   # 09:30 .. 10:30 inclusive
    assert out.summary.first == -10.0 and out.summary.last == -40.0
    assert out.summary.min == -40.0 and out.summary.minutes_since_last_sample == 0
    assert len(out.points) == 13


def test_kpi_series_downsampling_keeps_order_and_averages(ro):
    out = get_kpi_series(ro, GetKpiSeriesInput(ne_id="CR1", metric="cpu_pct", window_minutes=150, max_points=10))
    assert out.summary.count == 31 and len(out.points) == 10
    assert [p.ts for p in out.points] == sorted(p.ts for p in out.points)
    assert out.points[0].ts == "2026-01-15T08:00:00Z"
    assert out.points[0].value == 1.0      # mean of 0, 1, 2
    assert out.summary.mean == 15.0


def test_kpi_series_shows_element_gone_silent(ro):
    out = get_kpi_series(ro, GetKpiSeriesInput(ne_id="ONT1", metric="cpu_pct"))
    assert out.summary.last_ts == "2026-01-15T09:55:00Z"
    assert out.summary.minutes_since_last_sample == 35


def test_kpi_series_empty_window_is_not_an_error(ro):
    out = get_kpi_series(ro, GetKpiSeriesInput(ne_id="ONT1", metric="cpu_pct", window_minutes=30))
    assert out.points == [] and out.summary.count == 0 and out.summary.last is None


def test_kpi_series_per_port_metric_needs_port(ro):
    with pytest.raises(ToolInputError, match="AGG1-P2"):
        get_kpi_series(ro, GetKpiSeriesInput(ne_id="AGG1", metric="rx_power_dbm"))


def test_kpi_series_port_must_belong_to_element(ro):
    with pytest.raises(ToolInputError, match="does not belong"):
        get_kpi_series(ro, GetKpiSeriesInput(ne_id="CR1", port_id="AGG1-P2", metric="rx_power_dbm"))


def test_runbook_search_is_a_stub_until_day_4(ro):
    out = search_runbooks(ro, SearchRunbooksInput(query="fibre cut"))
    assert out.results == [] and "not available" in out.note
