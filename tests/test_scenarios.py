import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from netops.db.store import connect_readonly
from netops.sim.faults import KpiChange
from netops.sim.scenarios import ScenarioTruth, generate_scenario

# The two outage faults. The Day 4 faults behave differently and have their own contract tests.
OUTAGE_FAULTS = ("fibre_cut", "node_power_failure")


@pytest.fixture(params=OUTAGE_FAULTS)
def scenario(request, tmp_path):
    truth = generate_scenario(11, request.param, tmp_path)
    return truth, tmp_path / f"{truth.scenario_id}.db", tmp_path / f"{truth.scenario_id}.json"


def test_ground_truth_json_round_trips(scenario):
    truth, _, json_path = scenario
    loaded = ScenarioTruth.model_validate_json(json_path.read_text())
    assert loaded == truth
    assert loaded.difficulty == "easy" and not loaded.injected
    assert loaded.root_alarm_ids and loaded.impacted_services


def test_truth_alarm_ids_exist_in_db(scenario):
    truth, db, _ = scenario
    conn = connect_readonly(db)
    ids = {r[0] for r in conn.execute("SELECT alarm_id FROM alarms")}
    assert set(truth.root_alarm_ids) | set(truth.symptom_alarm_ids) == ids
    assert not set(truth.root_alarm_ids) & set(truth.symptom_alarm_ids)


def test_db_does_not_leak_ground_truth(scenario):
    """The agent queries this DB, so the fault type and the word 'root' must not appear in it."""
    truth, db, _ = scenario
    dump = "\n".join(sqlite3.connect(db).iterdump()).lower()
    assert truth.root_causes[0].fault_type not in dump
    assert "ground" not in dump and "'root'" not in dump


def test_impacted_services_match_db_paths(scenario):
    truth, db, _ = scenario
    conn = connect_readonly(db)
    rc = truth.root_causes[0]
    if rc.entity_type == "link":
        rows = conn.execute("SELECT DISTINCT service_id FROM service_hops WHERE link_id=?", (rc.entity_id,))
    else:
        rows = conn.execute(
            """SELECT DISTINCT h.service_id FROM service_hops h
               JOIN links l ON l.link_id = h.link_id
               JOIN ports p ON p.port_id IN (l.a_port, l.b_port)
               WHERE p.ne_id = ?""", (rc.entity_id,))
    assert sorted(r[0] for r in rows) == truth.impacted_services


def test_kpis_show_the_fault(scenario):
    truth, db, _ = scenario
    conn = connect_readonly(db)
    start = truth.fault_start.strftime("%Y-%m-%dT%H:%M:%SZ")
    rc = truth.root_causes[0]
    if rc.entity_type == "link":
        a_port, b_port = conn.execute("SELECT a_port, b_port FROM links WHERE link_id=?", (rc.entity_id,)).fetchone()
        before = conn.execute("SELECT MIN(value) FROM kpis WHERE port_id=? AND metric='rx_power_dbm' AND ts<?",
                              (a_port, start)).fetchone()[0]
        assert before > -20  # normal light before the cut
        after = conn.execute("SELECT DISTINCT value FROM kpis WHERE port_id IN (?,?) "
                             "AND metric='rx_power_dbm' AND ts>=?", (a_port, b_port, start)).fetchall()
        assert {r[0] for r in after} <= {-40.0}
    else:
        n_after = conn.execute("SELECT COUNT(*) FROM kpis WHERE ne_id=? AND ts>=?", (rc.entity_id, start)).fetchone()[0]
        n_before = conn.execute("SELECT COUNT(*) FROM kpis WHERE ne_id=? AND ts<?", (rc.entity_id, start)).fetchone()[0]
        assert n_after == 0 and n_before > 0


def test_generation_is_deterministic(tmp_path):
    t1 = generate_scenario(5, out_dir=tmp_path / "a")
    t2 = generate_scenario(5, out_dir=tmp_path / "b")
    assert t1 == t2
    dump = lambda p: list(sqlite3.connect(p).iterdump())
    assert dump(tmp_path / "a" / f"{t1.scenario_id}.db") == dump(tmp_path / "b" / f"{t2.scenario_id}.db")


def test_cli_runs(tmp_path, capsys):
    from netops.sim.scenarios import main
    main(["--seed", "2", "--fault", "fibre_cut", "--out", str(tmp_path), "--show-alarms"])
    out = capsys.readouterr().out
    assert "s0002-fibre_cut" in out and "loss_of_signal" in out
    assert json.loads((tmp_path / "s0002-fibre_cut.json").read_text())["seed"] == 2


def test_kpi_changes_shape_the_series():
    start = datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc)
    at = lambda minutes: start + timedelta(minutes=minutes)
    ramp = KpiChange("N", "P", "rx_power_dbm", start, to=-30.0, ramp=timedelta(minutes=20))
    assert [ramp.apply(at(m), -10.0) for m in (-5, 0, 10, 20, 60)] == [-10.0, -10.0, -20.0, -30.0, -30.0]
    spike = KpiChange("N", "P", "packet_loss_pct", start, to=8.0, until=at(5))
    assert [spike.apply(at(m), 0.0) for m in (-5, 0, 5)] == [0.0, 8.0, 0.0]


def test_every_linked_port_reports_traffic_kpis(tmp_path):
    truth = generate_scenario(11, "fibre_cut", tmp_path)
    conn = connect_readonly(tmp_path / f"{truth.scenario_id}.db")
    linked = conn.execute("SELECT 2 * COUNT(*) FROM links").fetchone()[0]
    for metric in ("utilization_pct", "packet_loss_pct", "latency_ms"):
        assert conn.execute("SELECT COUNT(DISTINCT port_id) FROM kpis WHERE metric = ?",
                            (metric,)).fetchone()[0] == linked


def test_cli_explains_a_fault_that_is_not_written_yet(tmp_path, capsys, monkeypatch):
    from netops.sim import faults, scenarios

    def stub(*args):
        raise NotImplementedError("faults.congestion: yours to write")

    monkeypatch.setitem(faults.FAULT_MODELS, "congestion", stub)
    with pytest.raises(SystemExit):
        scenarios.main(["--seed", "2", "--fault", "congestion", "--out", str(tmp_path)])
    assert "yours to write" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
