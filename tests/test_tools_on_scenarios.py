"""The read tools against generated scenarios: can the evidence for the true answer be found?

These do not test the agent. They check that the tools expose enough for a
careful engineer (or the agent) to reach the ground truth.
"""

import pytest

from netops.db.store import connect_readonly
from netops.sim.faults import FAULT_TYPES
from netops.sim.scenarios import generate_scenario
from netops.tools.alarms import list_active_alarms
from netops.tools.common import nms_now
from netops.tools.schemas import FindServicesOnInput, GetNeighborsInput, ListActiveAlarmsInput
from netops.tools.services import find_services_on
from netops.tools.topology import get_neighbors


@pytest.fixture(params=[(seed, fault) for seed in (3, 11) for fault in FAULT_TYPES])
def scenario(request, tmp_path):
    seed, fault = request.param
    truth = generate_scenario(seed, fault, tmp_path)
    conn = connect_readonly(tmp_path / f"{truth.scenario_id}.db")
    yield truth, conn
    conn.close()


def test_clock_matches_scenario_end(scenario):
    truth, conn = scenario
    assert nms_now(conn) == truth.window_end


def test_active_alarms_contain_every_ground_truth_alarm(scenario):
    truth, conn = scenario
    out = list_active_alarms(conn, ListActiveAlarmsInput(limit=200))
    assert {a.alarm_id for a in out.alarms} == set(truth.root_alarm_ids) | set(truth.symptom_alarm_ids)


def test_impact_of_true_root_cause_covers_impacted_services(scenario):
    truth, conn = scenario
    root = truth.root_causes[0]
    out = find_services_on(conn, FindServicesOnInput(entity_id=root.entity_id, limit=200))
    assert set(truth.impacted_services) <= {s.service_id for s in out.services}


def test_neighbors_work_on_a_full_network(scenario):
    truth, conn = scenario
    out = get_neighbors(conn, GetNeighborsInput(ne_id="CR01", depth=3))
    assert out.neighbors and not out.truncated
    assert all(1 <= n.distance <= 3 for n in out.neighbors)
