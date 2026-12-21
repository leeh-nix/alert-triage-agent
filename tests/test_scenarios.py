import json
import sqlite3

import pytest

from netops.db.store import connect_readonly
from netops.sim.faults import FAULT_TYPES
from netops.sim.scenarios import ScenarioTruth, generate_scenario


@pytest.fixture(params=FAULT_TYPES)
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
