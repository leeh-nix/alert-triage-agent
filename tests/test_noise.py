"""Background noise: unrelated alarms the agent must not blame."""

import random
import sqlite3
from datetime import datetime, timezone

import pytest

from netops.db.store import connect_readonly
from netops.sim.faults import inject, pick_target
from netops.sim.noise import NOISE_COUNTS, background_alarms
from netops.sim.scenarios import KPI_HISTORY, generate_scenario
from netops.sim.topology import build_topology

T0 = datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc)
CASCADE_CAUSES = {"loss_of_signal", "signal_degraded", "power_problem", "high_temperature", "card_reset",
                  "ne_unreachable", "service_unavailable", "service_degraded"}


@pytest.mark.parametrize("level", ["light", "heavy"])
@pytest.mark.parametrize("fault", ["fibre_cut", "node_power_failure"])
@pytest.mark.parametrize("seed", range(8))
def test_noise_is_minor_and_away_from_the_fault(seed, fault, level):
    topo, rng = build_topology(seed), random.Random(seed)
    effect = inject(topo, fault, pick_target(topo, fault, rng), T0, rng)
    noise = background_alarms(topo, effect, level, T0 - KPI_HISTORY, random.Random(1))

    low, high = NOISE_COUNTS[level]
    assert low <= len(noise) <= high
    involved = {a.ne_id for a in effect.alarms} | effect.silent_nes
    for a in noise:
        assert a.role == "noise" and a.severity in ("minor", "warning")
        assert a.ne_id not in involved
        assert a.probable_cause not in CASCADE_CAUSES
        assert T0 - KPI_HISTORY <= a.raised_at <= effect.end
        assert a.cleared_at is None or a.raised_at < a.cleared_at <= effect.end


def test_noise_none_adds_nothing():
    topo, rng = build_topology(1), random.Random(1)
    effect = inject(topo, "fibre_cut", pick_target(topo, "fibre_cut", rng), T0, rng)
    assert background_alarms(topo, effect, "none", T0, rng) == []


def test_noise_changes_the_alarm_list_but_not_the_answer(tmp_path):
    quiet = generate_scenario(11, "fibre_cut", tmp_path)
    noisy = generate_scenario(11, "fibre_cut", tmp_path, noise="heavy")
    assert quiet.scenario_id == "s0011-fibre_cut" and noisy.scenario_id == "s0011-fibre_cut-heavy"
    assert (quiet.difficulty, noisy.difficulty) == ("easy", "medium")
    assert noisy.root_causes == quiet.root_causes and noisy.impacted_services == quiet.impacted_services
    assert not quiet.noise_alarm_ids and len(noisy.noise_alarm_ids) >= NOISE_COUNTS["heavy"][0]

    conn = connect_readonly(tmp_path / f"{noisy.scenario_id}.db")
    ids = [r[0] for r in conn.execute("SELECT alarm_id FROM alarms ORDER BY raised_at, alarm_id")]
    assert ids == sorted(ids)  # still numbered by arrival, so an ID gives nothing away
    assert set(ids) == {*noisy.root_alarm_ids, *noisy.symptom_alarm_ids, *noisy.noise_alarm_ids}
    cleared = conn.execute("SELECT COUNT(*) FROM alarms WHERE cleared_at IS NOT NULL").fetchone()[0]
    assert 0 < cleared < len(noisy.noise_alarm_ids)

    dump = "\n".join(sqlite3.connect(tmp_path / f"{noisy.scenario_id}.db").iterdump()).lower()
    assert "noise" not in dump
