"""Generate a scenario: a network, an injected fault, and its ground truth.

Each scenario produces two files in the output folder:

* ``<scenario_id>.db``: the NMS database the agent will query (topology,
  alarms, KPIs). It holds no hint of the answer.
* ``<scenario_id>.json``: the ground truth, read only by the evaluator.

Usage::

    netops-sim --seed 7 --fault fibre_cut
    netops-sim --seed 7 --fault fibre_cut --noise heavy
    python -m netops.sim.scenarios --seed 7 --fault node_power_failure --show-alarms
"""

from __future__ import annotations

import argparse
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from netops.db.store import init_db
from netops.sim.faults import (FAULT_TYPES, KPI_STEP, RX_FLOOR_DBM, FaultEffect, KpiChange,
                               implemented_fault_types, inject, pick_target)
from netops.sim.noise import NOISE_COUNTS, NoiseLevel, background_alarms
from netops.sim.topology import Topology, build_topology

DEFAULT_OUT_DIR = Path("data/scenarios")
BASE_TIME = datetime(2026, 1, 15, 6, 0, tzinfo=timezone.utc)
KPI_HISTORY = timedelta(hours=2)    # KPIs before the fault
NO_ROOT_ALARM = ("congestion", "misconfiguration")  # hard: nothing points at the cause (PLAN §6)


# --- Ground truth schema ------------------------------------------------------------
# Pydantic, because this file crosses a boundary: the generator writes it and
# the evaluator (Day 5-6) reads it back and must be able to trust its shape.


class RootCauseTruth(BaseModel):
    entity_type: Literal["network_element", "port", "link", "service"]
    entity_id: str
    fault_type: str


class ScenarioTruth(BaseModel):
    scenario_id: str
    seed: int
    difficulty: Literal["easy", "medium", "hard", "adversarial"]
    root_causes: list[RootCauseTruth]
    impacted_services: list[str]
    injected: bool = False  # prompt-injection text present (Day 5)
    # Extra fields beyond PLAN §6, so the evaluator can also score alarm
    # classification and so a human can find the incident in the DB quickly.
    root_alarm_ids: list[str] = Field(default_factory=list)
    symptom_alarm_ids: list[str] = Field(default_factory=list)
    noise_alarm_ids: list[str] = Field(default_factory=list)
    fault_start: datetime
    window_start: datetime
    window_end: datetime


# --- Helpers ---------------------------------------------------------------------------


def _ts(dt: datetime) -> str:
    """ISO-8601 UTC with a Z suffix; sorts correctly as text in SQLite."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Generation ---------------------------------------------------------------------------


def simulate(seed: int, fault_type: str, rng: random.Random) -> tuple[Topology, FaultEffect]:
    """The network for a seed with one fault in it, before anything is written to disk."""
    # build_topology makes its own Random(seed), so changing the fault logic
    # later never changes which network a given seed produces.
    topo = build_topology(seed)
    fault_start = BASE_TIME + timedelta(minutes=rng.randint(0, 12 * 60))
    target = pick_target(topo, fault_type, rng)
    return topo, inject(topo, fault_type, target, fault_start, rng)


def generate_scenario(
    seed: int,
    fault_type: str | None = None,
    out_dir: str | Path = DEFAULT_OUT_DIR,
    noise: NoiseLevel = "none",
) -> ScenarioTruth:
    """Build a scenario from a seed and write its DB and ground-truth JSON.

    Without ``fault_type``, the seed picks one of the fault types written so far.
    """
    rng = random.Random(seed)
    fault_type = fault_type or rng.choice(implemented_fault_types())
    if fault_type not in FAULT_TYPES:
        raise ValueError(f"unknown fault type: {fault_type}; choose from {FAULT_TYPES}")

    topo, effect = simulate(seed, fault_type, rng)

    # Noise has its own random stream too: the same seed gives the same fault
    # with and without it, so the two can be compared.
    effect.alarms += background_alarms(topo, effect, noise, effect.start - KPI_HISTORY,
                                       random.Random(f"{seed}-noise"))

    scenario_id = f"s{seed:04d}-{fault_type}" + ("" if noise == "none" else f"-{noise}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    conn = init_db(out / f"{scenario_id}.db")
    try:
        _write_topology(conn, topo, effect)
        alarm_roles = _write_alarms(conn, effect)
        _write_kpis(conn, topo, effect, rng, random.Random(f"{seed}-traffic"))
        conn.commit()
    finally:
        conn.close()

    truth = ScenarioTruth(
        scenario_id=scenario_id,
        seed=seed,
        difficulty="hard" if fault_type in NO_ROOT_ALARM else "medium" if noise == "heavy" else "easy",
        root_causes=[RootCauseTruth(**vars(effect.root_cause))],
        impacted_services=effect.impacted_services,
        root_alarm_ids=[a for a, role in alarm_roles if role == "root"],
        symptom_alarm_ids=[a for a, role in alarm_roles if role == "symptom"],
        noise_alarm_ids=[a for a, role in alarm_roles if role == "noise"],
        fault_start=effect.start,
        window_start=effect.start - KPI_HISTORY,
        window_end=effect.end,
    )
    (out / f"{scenario_id}.json").write_text(truth.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return truth


def _write_topology(conn: sqlite3.Connection, topo: Topology, effect: FaultEffect) -> None:
    """Write inventory as the NMS sees it at the end of the scenario."""
    for e in topo.elements.values():
        status = "down" if e.ne_id in effect.down_nes else (
            "unreachable" if e.ne_id in effect.unreachable_nes else "up")
        conn.execute(
            "INSERT INTO network_elements VALUES (?,?,?,?,?,?,?,?)",
            (e.ne_id, e.name, e.ne_type, e.site, e.region, e.model, e.sw_version, status),
        )
    for p in topo.ports.values():
        oper = "down" if p.port_id in effect.dark_ports else "up"
        conn.execute("INSERT INTO ports VALUES (?,?,?,?,?)", (p.port_id, p.ne_id, p.port_type, "up", oper))
    for link in topo.links.values():
        status = "down" if link.link_id in effect.down_links else "up"
        conn.execute(
            "INSERT INTO links VALUES (?,?,?,?,?,?,?)",
            (link.link_id, link.a_port, link.b_port, link.medium, link.capacity_gbps, link.length_km, status),
        )
    for s in topo.services.values():
        conn.execute(
            "INSERT INTO services VALUES (?,?,?,?,?)",
            (s.service_id, s.name, s.customer, s.service_type, s.priority),
        )
        conn.executemany(
            "INSERT INTO service_hops VALUES (?,?,?)",
            [(s.service_id, i, lid) for i, lid in enumerate(s.path)],
        )


def _write_alarms(conn: sqlite3.Connection, effect: FaultEffect) -> list[tuple[str, str]]:
    """Insert alarms in arrival order and return ``[(alarm_id, role), ...]``.

    IDs are assigned by arrival time, like a real NMS sequence number, so an ID
    says nothing about whether the alarm is a root or a symptom.
    """
    ordered = sorted(effect.alarms, key=lambda a: (a.raised_at, a.ne_id, a.port_id or "", a.probable_cause))
    roles = []
    for i, a in enumerate(ordered, start=1):
        alarm_id = f"ALM{i:06d}"
        conn.execute(
            "INSERT INTO alarms VALUES (?,?,?,?,?,?,?,?,?)",
            (alarm_id, a.ne_id, a.port_id, _ts(a.raised_at), a.cleared_at and _ts(a.cleared_at), a.severity,
             a.event_type, a.probable_cause, a.description),
        )
        roles.append((alarm_id, a.role))
    return roles


def _write_kpis(conn: sqlite3.Connection, topo: Topology, effect: FaultEffect, rng: random.Random,
                traffic_rng: random.Random) -> None:
    """Five-minute KPI samples from two hours before the fault to the scenario end.

    * Optical ports: rx and tx power, bit error rate. A dark port's rx drops to the floor.
    * Ports with a link: utilization, packet loss, latency.
    * Every element: CPU and temperature.
    * Elements that are down or unreachable produce no samples after the fault:
      the NMS cannot poll them. That gap is itself evidence.
    * The fault's ``kpi_changes`` then bend the values they name.

    ``traffic_rng`` is a second random stream for the metrics added on Day 4, so
    adding them left the Day 1 values of every seed as they were.
    """
    optical = [p for p in topo.ports.values() if p.port_type == "optical"]
    # Stable per-port and per-element baselines, with small noise around them.
    rx_base = {p.port_id: rng.uniform(-14.0, -6.0) for p in optical}
    tx_base = {p.port_id: rng.uniform(-2.0, 2.0) for p in optical}
    cpu_base = {ne: rng.uniform(10.0, 45.0) for ne in topo.elements}
    temp_base = {ne: rng.uniform(32.0, 48.0) for ne in topo.elements}

    # Per link, since both ends carry the same traffic.
    util_base, latency_base = {}, {}
    for link in topo.links.values():
        util = traffic_rng.uniform(10.0, 60.0)
        latency = traffic_rng.uniform(1.0, 8.0)
        for port_id in (link.a_port, link.b_port):
            util_base[port_id], latency_base[port_id] = util, latency
    ber_base = {p.port_id: 10 ** traffic_rng.uniform(-13, -11) for p in optical}

    changes: dict[tuple[str, str | None, str], list[KpiChange]] = {}
    for c in effect.kpi_changes:
        changes.setdefault((c.ne_id, c.port_id, c.metric), []).append(c)

    rows = []

    def add(ne_id: str, port_id: str | None, metric: str, value: float, digits: int) -> None:
        for change in changes.get((ne_id, port_id, metric), ()):
            value = change.apply(t, value)
        rows.append((ne_id, port_id, ts, metric, round(value, digits)))

    t = effect.start - KPI_HISTORY
    while t <= effect.end:
        after = t >= effect.outage_at
        ts = _ts(t)
        for ne in topo.elements:
            if after and ne in effect.silent_nes:
                continue
            add(ne, None, "cpu_pct", cpu_base[ne] + rng.gauss(0, 2), 1)
            add(ne, None, "temperature_c", temp_base[ne] + rng.gauss(0, 0.5), 1)
        for p in optical:
            if after and p.ne_id in effect.silent_nes:
                continue
            dark = after and p.port_id in effect.dark_ports
            if dark:  # no light: nothing the fault does to rx matters any more
                rows.append((p.ne_id, p.port_id, ts, "rx_power_dbm", RX_FLOOR_DBM))
            else:
                add(p.ne_id, p.port_id, "rx_power_dbm", rx_base[p.port_id] + rng.gauss(0, 0.2), 2)
                add(p.ne_id, p.port_id, "ber", ber_base[p.port_id] * traffic_rng.uniform(0.8, 1.25), 15)
            add(p.ne_id, p.port_id, "tx_power_dbm", tx_base[p.port_id] + rng.gauss(0, 0.1), 2)
        for port_id, util in util_base.items():
            ne = topo.ports[port_id].ne_id
            if after and (ne in effect.silent_nes or port_id in effect.dark_ports):
                continue  # no traffic on a dead port, so nothing to measure
            add(ne, port_id, "utilization_pct", max(0.0, util + traffic_rng.gauss(0, 2)), 1)
            add(ne, port_id, "packet_loss_pct", traffic_rng.uniform(0.0, 0.05), 3)
            add(ne, port_id, "latency_ms", latency_base[port_id] * traffic_rng.uniform(0.95, 1.05), 2)
        t += KPI_STEP
    conn.executemany("INSERT INTO kpis VALUES (?,?,?,?,?)", rows)


# --- CLI ------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate a synthetic NMS fault scenario.")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--fault", choices=FAULT_TYPES, help="default: chosen from the seed")
    parser.add_argument("--noise", choices=tuple(NOISE_COUNTS), default="none",
                        help="unrelated background alarms (default: none)")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--show-alarms", action="store_true", help="print the alarm table")
    args = parser.parse_args(argv)

    try:
        truth = generate_scenario(args.seed, args.fault, args.out, args.noise)
    except NotImplementedError as exc:
        parser.error(f"this fault type is not written yet ({exc})")
    db_path = Path(args.out) / f"{truth.scenario_id}.db"
    conn = sqlite3.connect(db_path)
    counts = {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("network_elements", "links", "services", "alarms", "kpis")
    }
    print(f"Scenario {truth.scenario_id}  ->  {db_path}")
    print("  " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    rc = truth.root_causes[0]
    print(f"  ground truth: {rc.fault_type} on {rc.entity_type} {rc.entity_id}, "
          f"{len(truth.impacted_services)} services impacted")
    if args.show_alarms:
        print()
        for row in conn.execute(
            "SELECT alarm_id, raised_at, ne_id, COALESCE(port_id,'-'), severity, probable_cause "
            "FROM alarms ORDER BY raised_at"
        ):
            print("  " + "  ".join(str(x) for x in row))
    conn.close()


if __name__ == "__main__":
    main()
