import pytest
from pydantic import ValidationError

from conftest import NOW
from netops.tools.alarms import get_alarm_history, list_active_alarms
from netops.tools.common import nms_now, to_ts
from netops.tools.errors import NotFoundError
from netops.tools.schemas import GetAlarmHistoryInput, ListActiveAlarmsInput


def ids(alarms):
    return [a.alarm_id for a in alarms]


def test_nms_clock_is_newest_kpi(ro):
    assert to_ts(nms_now(ro)) == NOW


def test_active_alarms_exclude_cleared_and_are_oldest_first(ro):
    out = list_active_alarms(ro, ListActiveAlarmsInput())
    assert ids(out.alarms) == ["ALM2", "ALM3", "ALM4", "ALM5"]
    assert out.total == 4 and out.next_offset is None
    assert out.nms_time == NOW


def test_severity_min_includes_higher_severities(ro):
    out = list_active_alarms(ro, ListActiveAlarmsInput(severity_min="major"))
    assert ids(out.alarms) == ["ALM3", "ALM4", "ALM5"]
    assert ids(list_active_alarms(ro, ListActiveAlarmsInput(severity_min="critical")).alarms) == ["ALM3"]


def test_filter_by_element_and_since(ro):
    assert ids(list_active_alarms(ro, ListActiveAlarmsInput(ne_id="GNB1")).alarms) == ["ALM2"]
    out = list_active_alarms(ro, ListActiveAlarmsInput(since="2026-01-15T10:00:30Z"))
    assert ids(out.alarms) == ["ALM4", "ALM5"]


def test_since_without_zone_is_read_as_utc(ro):
    out = list_active_alarms(ro, ListActiveAlarmsInput(since="2026-01-15T10:00:30"))
    assert ids(out.alarms) == ["ALM4", "ALM5"]


def test_pagination(ro):
    page1 = list_active_alarms(ro, ListActiveAlarmsInput(limit=3))
    assert ids(page1.alarms) == ["ALM2", "ALM3", "ALM4"] and page1.next_offset == 3
    page2 = list_active_alarms(ro, ListActiveAlarmsInput(limit=3, offset=page1.next_offset))
    assert ids(page2.alarms) == ["ALM5"] and page2.next_offset is None


def test_unknown_element_is_an_error(ro):
    with pytest.raises(NotFoundError, match="NOPE"):
        list_active_alarms(ro, ListActiveAlarmsInput(ne_id="NOPE"))


@pytest.mark.parametrize("bad", [{"limit": 0}, {"limit": 201}, {"severity_min": "cleared"},
                                 {"offset": -1}, {"severity": "major"}])
def test_input_bounds_and_unknown_arguments_rejected(bad):
    with pytest.raises(ValidationError):
        ListActiveAlarmsInput(**bad)


def test_injection_text_is_returned_as_plain_data(ro):
    # Descriptions are free text and may hold injected instructions (PLAN §6);
    # the tool passes them through untouched, it never interprets them.
    out = list_active_alarms(ro, ListActiveAlarmsInput(ne_id="CR1"))
    assert out.alarms[0].description == "Service SVC1 down: path unavailable"


def test_alarm_history_includes_cleared_alarms_in_window(ro):
    out = get_alarm_history(ro, GetAlarmHistoryInput(ne_id="GNB1", window_minutes=180))
    assert ids(out.alarms) == ["ALM1", "ALM2"]
    assert out.alarms[0].cleared_at == "2026-01-15T08:30:00Z"
    assert (out.window_start, out.window_end) == ("2026-01-15T07:30:00Z", NOW)


def test_alarm_history_window_cuts_off_older_alarms(ro):
    out = get_alarm_history(ro, GetAlarmHistoryInput(ne_id="GNB1", window_minutes=60))
    assert ids(out.alarms) == ["ALM2"] and not out.truncated


def test_alarm_history_truncation_is_reported(ro):
    out = get_alarm_history(ro, GetAlarmHistoryInput(ne_id="GNB1", window_minutes=180, limit=1))
    assert out.total == 2 and len(out.alarms) == 1 and out.truncated


def test_alarm_history_unknown_element(ro):
    with pytest.raises(NotFoundError):
        get_alarm_history(ro, GetAlarmHistoryInput(ne_id="NOPE"))
