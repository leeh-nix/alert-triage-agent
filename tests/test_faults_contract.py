"""Contract tests for the five Day 4 fault models in sim/faults.py (you write the implementation).

Each test is skipped while its function still raises NotImplementedError, and
runs the moment you implement it. They define *what* a fault must look like in
the ground truth and the database, not how you build it.

Most checks read the generated scenario database, because that is all the
agent will ever see.
"""

from __future__ import annotations

import random
import sqlite3
from collections import defaultdict
from datetime import timedelta

import pytest

from netops.db.store import connect_readonly
from netops.sim import faults
from netops.sim.scenarios import generate_scenario, simulate
from netops.tools.common import nms_now

SEEDS = range(5)
NEW_FAULTS = ("laser_degradation", "fan_failure", "link_flapping", "congestion", "misconfiguration")


class Case:
    """One injected fault, with its topology, its effect and its database."""

    def __init__(self, fault, seed, tmp_path):
        try:
            self.topo, self.effect = simulate(seed, fault, random.Random(seed))
        except NotImplementedError as exc:
            pytest.skip(str(exc))
        self.target = self.effect.root_cause.entity_id
        self.truth = generate_scenario(seed, fault, tmp_path)
        self.db_path = tmp_path / f"{self.truth.scenario_id}.db"
        self.db = connect_readonly(self.db_path)

    def alarms(self, cause=None, role=None):
        return [a for a in self.effect.alarms
                if cause in (None, a.probable_cause) and role in (None, a.role)]

    def kpi(self, ne_id, port_id, metric, since=None, until=None):
        """Values from the scenario database, oldest first."""
        rows = self.db.execute(
            "SELECT ts, value FROM kpis WHERE ne_id = ? AND port_id IS ? AND metric = ? ORDER BY ts",
            (ne_id, port_id, metric)).fetchall()
        fmt = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
        return [r["value"] for r in rows if (since is None or r["ts"] >= fmt(since))
                and (until is None or r["ts"] < fmt(until))]

    def services_on_link(self, link_id):
        return sorted(s for s, svc in self.topo.services.items() if link_id in svc.path)

    def assert_nothing_is_down(self):
        e = self.effect
        assert not (e.down_links or e.down_nes or e.unreachable_nes or e.dark_ports)

    def assert_one_degraded_alarm_per_impacted_service(self):
        """service_degraded: a QoS warning, still active, on the core router where the service ends."""
        degraded = self.alarms("service_degraded")
        assert len(degraded) == len(self.effect.impacted_services)
        for sid in self.effect.impacted_services:
            [a] = [a for a in degraded if f"Service {sid} " in a.description]
            assert a.ne_id == self.topo.services[sid].head_ne and a.port_id is None
            assert (a.role, a.severity, a.event_type) == ("symptom", "warning", "quality_of_service")
            assert a.cleared_at is None


@pytest.fixture
def case(request, tmp_path):
    made = []

    def make(fault, seed):
        made.append(Case(fault, seed, tmp_path))
        return made[-1]

    yield make
    for c in made:
        c.db.close()


# --- Every fault ----------------------------------------------------------------------------


@pytest.mark.parametrize("fault", NEW_FAULTS)
@pytest.mark.parametrize("seed", SEEDS)
def test_common_contract(case, tmp_path, fault, seed):
    c = case(fault, seed)
    e, truth = c.effect, c.truth
    assert e.root_cause.fault_type == fault
    assert truth.root_causes[0].entity_id == c.target
    assert e.impacted_services and e.impacted_services == sorted(set(e.impacted_services))
    assert e.alarms, "with no alarm at all, nobody would know there is a fault"
    for a in e.alarms:
        assert a.role in ("root", "symptom") and e.start <= a.raised_at <= e.end
        assert a.cleared_at is None or a.raised_at < a.cleared_at <= e.end

    # What the agent sees must not name the answer, in either spelling.
    dump = "\n".join(sqlite3.connect(c.db_path).iterdump()).lower()
    assert fault not in dump and fault.replace("_", " ") not in dump

    # Something must still be active, or list_active_alarms would show a healthy network.
    assert c.db.execute("SELECT COUNT(*) FROM alarms WHERE cleared_at IS NULL").fetchone()[0] >= 1
    assert nms_now(c.db) == truth.window_end

    again = generate_scenario(seed, fault, tmp_path / "again")
    assert again == truth  # same seed, same scenario: use the rng you are given, never the random module


# --- laser_degradation -----------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_laser_degradation(case, seed):
    c = case("laser_degradation", seed)
    e, topo = c.effect, c.topo
    [link] = [l for l in topo.links.values() if c.target in (l.a_port, l.b_port)]
    far = link.b_port if c.target == link.a_port else link.a_port
    near_ne, far_ne = topo.ports[c.target].ne_id, topo.ports[far].ne_id

    assert e.root_cause.entity_type == "port"  # the port whose laser is dying, not the one that notices
    assert e.down_links == {link.link_id}
    assert timedelta(hours=2) <= e.outage_at - e.start <= timedelta(hours=6)
    assert e.observe_for >= (e.outage_at - e.start) + timedelta(minutes=30)
    assert e.impacted_services == c.services_on_link(link.link_id)

    # First a minor warning from the receiving end, hours later loss of signal.
    [warning] = c.alarms("signal_degraded")
    assert (warning.port_id, warning.role, warning.severity) == (far, "root", "minor")
    assert warning.raised_at < e.outage_at
    for a in c.alarms("loss_of_signal"):
        assert a.raised_at >= e.outage_at and a.severity == "critical"
        assert a.role == ("root" if a.port_id == far else "symptom")
    assert {a.port_id for a in c.alarms("loss_of_signal")} == {
        p for p in (far, c.target) if topo.ports[p].ne_id not in e.unreachable_nes}
    assert len(c.alarms("service_unavailable")) == len(e.impacted_services)
    assert all(a.raised_at >= e.outage_at for a in c.alarms("service_unavailable"))

    # KPIs: transmit power sags at the bad port, receive power and BER follow at the far end.
    start, outage = e.start, e.outage_at
    halfway = start + (e.outage_at - e.start) / 2
    for ne, port, metric, drop in ((far_ne, far, "rx_power_dbm", 6), (near_ne, c.target, "tx_power_dbm", 3)):
        before = c.kpi(ne, port, metric, until=start)
        during = c.kpi(ne, port, metric, since=start, until=outage)
        assert before[-1] - min(during) >= drop
        half = c.kpi(ne, port, metric, since=start, until=halfway)
        assert before[-1] - half[-1] < before[-1] - min(during), "a gradual slide, not a step"
    assert max(c.kpi(far_ne, far, "ber", since=start, until=outage)) >= 1e-6


# --- fan_failure ------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_fan_failure(case, seed):
    c = case("fan_failure", seed)
    e, topo = c.effect, c.topo
    assert e.root_cause.entity_type == "network_element"
    c.assert_nothing_is_down()  # it overheats and stumbles; it does not die
    assert e.impacted_services == sorted(s for s in topo.services if c.target in topo.path_elements(s))

    [root] = c.alarms(role="root")
    assert (root.ne_id, root.port_id, root.probable_cause) == (c.target, None, "high_temperature")
    assert (root.severity, root.event_type, root.cleared_at) == ("major", "environmental", None)
    assert root.raised_at >= e.start + timedelta(minutes=10)  # heat takes time

    resets = c.alarms("card_reset")
    assert resets and all((a.ne_id, a.role, a.event_type) == (c.target, "symptom", "equipment") for a in resets)
    facing = {topo.port_facing(l, n) for l in topo.links_of(c.target) for n in topo.link_ends(l) if n != c.target}
    flaps = c.alarms("loss_of_signal")
    assert flaps
    for a in flaps:
        assert a.port_id in facing and a.role == "symptom"
        assert a.raised_at >= min(r.raised_at for r in resets)
        assert a.cleared_at and a.cleared_at - a.raised_at <= timedelta(minutes=2)

    start = c.truth.fault_start
    before = c.kpi(c.target, None, "temperature_c", until=start)
    after = c.kpi(c.target, None, "temperature_c", since=start)
    assert max(before) < 60 and max(after) >= 75
    assert after[1] < 65, "it climbs, it does not jump"


# --- link_flapping ----------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_link_flapping(case, seed):
    c = case("link_flapping", seed)
    e, link = c.effect, c.topo.links[c.target]
    assert e.root_cause.entity_type == "link"
    c.assert_nothing_is_down()  # it always comes back, so at the end it is up
    assert e.impacted_services == c.services_on_link(c.target)
    c.assert_one_degraded_alarm_per_impacted_service()

    by_port = defaultdict(list)
    for a in c.alarms(role="root"):
        assert a.probable_cause == "loss_of_signal" and a.cleared_at is not None
        by_port[a.port_id].append(a)
    assert set(by_port) == {link.a_port, link.b_port}
    for flaps in by_port.values():
        flaps.sort(key=lambda a: a.raised_at)
        assert len(flaps) >= 3
        assert all(x.cleared_at < y.raised_at for x, y in zip(flaps, flaps[1:])), "up before it drops again"

    for port in (link.a_port, link.b_port):
        loss = c.kpi(c.topo.ports[port].ne_id, port, "packet_loss_pct", since=c.truth.fault_start)
        assert max(loss) >= 5 and min(loss) < 1, "spikes, with quiet samples between them"


# --- congestion --------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_congestion(case, seed):
    c = case("congestion", seed)
    link = c.topo.links[c.target]
    assert c.effect.root_cause.entity_type == "link"
    c.assert_nothing_is_down()
    assert c.alarms(role="root") == []
    assert c.effect.impacted_services == c.services_on_link(c.target)
    c.assert_one_degraded_alarm_per_impacted_service()
    assert len(c.effect.alarms) == len(c.effect.impacted_services)  # nothing else alarms

    start = c.truth.fault_start
    for port in (link.a_port, link.b_port):
        ne = c.topo.ports[port].ne_id
        assert max(c.kpi(ne, port, "utilization_pct", until=start)) < 80
        assert c.kpi(ne, port, "utilization_pct")[-1] > 90
        assert c.kpi(ne, port, "packet_loss_pct")[-1] >= 1
        assert c.kpi(ne, port, "latency_ms")[-1] >= 2 * max(c.kpi(ne, port, "latency_ms", until=start))


# --- misconfiguration ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_misconfiguration(case, seed):
    c = case("misconfiguration", seed)
    e = c.effect
    assert e.root_cause.entity_type == "service"
    c.assert_nothing_is_down()
    assert e.impacted_services == [c.target]  # one service only: that is the clue
    assert e.kpi_changes == []                # and every counter is normal
    [a] = e.alarms
    assert (a.probable_cause, a.role, a.severity) == ("service_unavailable", "symptom", "major")
    assert a.ne_id == c.topo.services[c.target].head_ne and a.cleared_at is None


# --- A list of what is left ------------------------------------------------------------------------


def test_implemented_fault_types_tracks_the_stubs():
    done = faults.implemented_fault_types()
    assert set(done) >= {"fibre_cut", "node_power_failure"} and set(done) <= set(faults.FAULT_TYPES)
