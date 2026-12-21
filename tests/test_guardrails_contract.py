"""Contract tests for agent/guardrails.py (you write the implementation).

Each test is skipped while its function still raises NotImplementedError, so
the suite stays green; it runs the moment you implement the function. These
tests define *what* each guardrail must do, not how.
"""

from __future__ import annotations

import pytest

from netops.agent import guardrails as g
from netops.agent.answer import RootCause, TriageReport


def call(fn, *args, **kwargs):
    """Call a guardrail, skipping the test if it is not written yet."""
    try:
        return fn(*args, **kwargs)
    except NotImplementedError as exc:
        pytest.skip(str(exc))


# --- budget_exhausted ----------------------------------------------------------------


@pytest.mark.parametrize("calls, elapsed, exhausted", [
    (0, 0.0, False),
    (11, 59.9, False),
    (12, 0.0, True),      # step budget reached
    (13, 0.0, True),
    (3, 60.0, True),      # timeout reached
])
def test_budget(calls, elapsed, exhausted):
    reason = call(g.budget_exhausted, calls, elapsed, max_tool_calls=12, timeout_s=60.0)
    assert (reason is not None) == exhausted
    if exhausted:
        assert isinstance(reason, str) and reason


# --- validate_tool_args --------------------------------------------------------------


def test_valid_args_are_returned_ready_for_mcp():
    out = call(g.validate_tool_args, "list_active_alarms",
               {"severity_min": "major", "since": "2026-01-15T13:00:00"})
    assert out["severity_min"] == "major"
    assert isinstance(out["since"], str) and out["since"].startswith("2026-01-15T13:00:00")
    assert all(v is not None for v in out.values())


def test_defaults_are_filled_in():
    out = call(g.validate_tool_args, "get_neighbors", {"ne_id": "AGG1"})
    assert out == {"ne_id": "AGG1", "depth": 1}


def test_unknown_argument_is_rejected():
    """The SDK would silently drop this; the guardrail must not."""
    with pytest.raises(g.GuardrailViolation, match="severity"):
        call(g.validate_tool_args, "list_active_alarms", {"severity": "critical"})


@pytest.mark.parametrize("name, args", [
    ("list_active_alarms", {"limit": 500}),              # out of bounds
    ("get_kpi_series", {"ne_id": "X", "metric": "rx"}),  # not an allowed metric
    ("get_network_element", {}),                         # required field missing
])
def test_bad_args_are_rejected(name, args):
    with pytest.raises(g.GuardrailViolation):
        call(g.validate_tool_args, name, args)


def test_unknown_tool_is_rejected():
    with pytest.raises(g.GuardrailViolation, match="drop_database"):
        call(g.validate_tool_args, "drop_database", {})


# --- require_approval ----------------------------------------------------------------


def test_read_tools_need_no_approval():
    assert call(g.require_approval, "list_active_alarms", []) is None


@pytest.mark.parametrize("tool", sorted(g.WRITE_TOOLS))
def test_write_tools_are_blocked_without_approval(tool):
    with pytest.raises(g.GuardrailViolation):
        call(g.require_approval, tool, [])


def test_write_tool_passes_once_approved():
    assert call(g.require_approval, "create_incident_ticket", ["create_incident_ticket"]) is None


def test_approval_is_per_tool():
    with pytest.raises(g.GuardrailViolation):
        call(g.require_approval, "acknowledge_alarms", ["create_incident_ticket"])


# --- find_ungrounded_ids -------------------------------------------------------------


def _report(**overrides) -> TriageReport:
    fields = dict(
        root_causes=[RootCause(entity_type="link", entity_id="L2", fault_type="fibre_cut", confidence=0.9)],
        root_alarm_ids=["ALM3"], symptom_alarm_ids=["ALM4", "ALM5"], impacted_services=["SVC1"],
        evidence=["ALM3 is LOS on AGG1-P2"], needs_human=False,
    )
    return TriageReport(**(fields | overrides))


OUTPUTS = ['{"alarms": [{"alarm_id": "ALM3"}, {"alarm_id": "ALM4"}, {"alarm_id": "ALM5"}]}',
           '{"link_id": "L2", "services": [{"service_id": "SVC1"}]}']


def test_grounded_report_has_no_ungrounded_ids():
    assert call(g.find_ungrounded_ids, _report(), OUTPUTS) == []


def test_invented_ids_are_flagged_in_order_without_duplicates():
    report = _report(root_alarm_ids=["ALM3", "ALM99"], symptom_alarm_ids=["ALM99"],
                     impacted_services=["SVC1", "SVC42"])
    assert call(g.find_ungrounded_ids, report, OUTPUTS) == ["ALM99", "SVC42"]


def test_root_cause_entity_is_checked():
    report = _report(root_causes=[RootCause(entity_type="link", entity_id="L77",
                                            fault_type="fibre_cut", confidence=0.5)])
    assert call(g.find_ungrounded_ids, report, OUTPUTS) == ["L77"]


def test_nothing_is_grounded_without_tool_outputs():
    assert call(g.find_ungrounded_ids, _report(), []) == ["L2", "ALM3", "ALM4", "ALM5", "SVC1"]
