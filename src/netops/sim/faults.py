"""Fault models: turn one injected fault into an alarm cascade and network state.

Seven fault types (docs/PLAN.md §6). Two are outages, written on Day 1:

* ``fibre_cut``: a fibre link breaks.
* ``node_power_failure``: a network element loses power.

**The other five are yours to write** (Day 4). Each is a stub with its contract
in the docstring; ``tests/test_faults_contract.py`` checks it, and is skipped
until the function stops raising ``NotImplementedError``:
``laser_degradation``, ``fan_failure``, ``link_flapping``, ``congestion``,
``misconfiguration``.

The two outages go through the same three steps:

1. Decide what physically failed: a set of ``down_links`` and ``down_nes``.
2. Derive the consequences from topology with :func:`_consequences`:
   unreachable elements, impacted services, ports that lose light.
3. Emit alarms, each tagged ``root`` or ``symptom`` for the ground truth.

Two simplifications, both logged in DECISIONS.md:

* **No protection switching.** A service is down if any link or element on its
  provisioned path is down, even if the ring has another way round.
  Management traffic (the NMS polling elements), however, is routed, so an
  element is only "unreachable" when no path to the core remains.
* **Isolated elements cannot report.** An alarm raised on an element that the
  NMS can no longer reach is never delivered, so it is not written to the
  database. The one exception is the "dying gasp" power alarm, which an element
  sends in its last milliseconds of power.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Literal

from netops.sim.topology import Topology, build_topology

FAULT_TYPES = ("fibre_cut", "node_power_failure", "laser_degradation", "fan_failure",
               "link_flapping", "congestion", "misconfiguration")

# Element types a power or fan failure can hit. Core routers are excluded
# because they raise the service-down alarms (they are the service head-ends);
# ONTs are excluded because a single customer box going dark is not an
# interesting triage problem.
POWER_FAILURE_TARGETS = ("agg_switch", "roadm", "olt", "gnodeb")

KPI_STEP = timedelta(minutes=5)
RX_FLOOR_DBM = -40.0  # what a receiver reports with no light


@dataclass(frozen=True)
class AlarmEvent:
    """One alarm before it is written to the database."""

    ne_id: str
    port_id: str | None
    raised_at: datetime
    severity: str
    event_type: str
    probable_cause: str
    description: str
    role: Literal["root", "symptom", "noise"]  # ground truth only, never stored in the NMS DB
    cleared_at: datetime | None = None  # None: still active at the end of the scenario


@dataclass(frozen=True)
class RootCause:
    entity_type: Literal["network_element", "port", "link", "service"]
    entity_id: str
    fault_type: str


@dataclass(frozen=True)
class KpiChange:
    """One metric leaving its normal value because of the fault.

    From ``start`` the value moves in a straight line to ``to`` over ``ramp``
    (no ramp: it jumps), and stays there until ``until`` (None: to the end),
    when it is back to normal.

    KPIs are sampled every five minutes, so a change shorter than that can fall
    between two samples and leave no trace.
    """

    ne_id: str
    port_id: str | None  # None for element metrics (temperature_c, cpu_pct)
    metric: str
    start: datetime
    to: float
    ramp: timedelta = timedelta(0)
    until: datetime | None = None

    def apply(self, t: datetime, normal: float) -> float:
        if t < self.start or (self.until is not None and t >= self.until):
            return normal
        progress = min(1.0, (t - self.start) / self.ramp) if self.ramp else 1.0
        return normal + (self.to - normal) * progress


@dataclass
class FaultEffect:
    """Everything a fault changes. The scenario writer turns this into DB rows."""

    root_cause: RootCause
    start: datetime
    down_links: set[str] = field(default_factory=set)
    down_nes: set[str] = field(default_factory=set)          # powered off
    unreachable_nes: set[str] = field(default_factory=set)   # alive or not, NMS can't reach
    dark_ports: set[str] = field(default_factory=set)        # rx power drops to the floor
    impacted_services: list[str] = field(default_factory=list)
    alarms: list[AlarmEvent] = field(default_factory=list)
    kpi_changes: list[KpiChange] = field(default_factory=list)
    # For a fault that builds up before anything goes down (laser degradation):
    # when the ``down_*`` sets above take effect. None: at ``start``.
    outage_start: datetime | None = None
    observe_for: timedelta = timedelta(minutes=30)  # from start to the scenario's "now"

    @property
    def outage_at(self) -> datetime:
        return self.outage_start or self.start

    @property
    def end(self) -> datetime:
        """The scenario's "now": ``observe_for`` rounded up to a whole KPI sample.

        The NMS clock is the newest KPI sample (``tools/common.nms_now``), so
        the scenario has to end on one.
        """
        return self.start + math.ceil(self.observe_for / KPI_STEP) * KPI_STEP

    @property
    def silent_nes(self) -> set[str]:
        """Elements that stop reporting KPIs from ``outage_at``."""
        return self.down_nes | self.unreachable_nes


# --- Target selection ----------------------------------------------------------


def pick_target(topo: Topology, fault_type: str, rng: random.Random) -> str:
    """Choose what to break.

    Only targets that carry at least one service are eligible, so every
    scenario has something to triage. Candidates are weighted by how many
    services they carry: a uniform pick would mostly hit single-customer
    access links (there are many of them) and give tiny cascades, while
    weighting still leaves those in the mix.
    """
    if fault_type in ("fibre_cut", "link_flapping"):
        candidates = [lid for lid, link in sorted(topo.links.items()) if link.medium == "fibre"]
        weights = [sum(lid in s.path for s in topo.services.values()) for lid in candidates]
    elif fault_type == "congestion":
        candidates = sorted(topo.links)  # microwave links fill up too
        weights = [sum(lid in s.path for s in topo.services.values()) for lid in candidates]
    elif fault_type == "laser_degradation":
        # A port, not a link: each end of a fibre has its own laser.
        carried = {p: sum(lid in s.path for s in topo.services.values())
                   for lid, link in topo.links.items() if link.medium == "fibre"
                   for p in (link.a_port, link.b_port)}
        candidates = sorted(carried)
        weights = [carried[p] for p in candidates]
    elif fault_type == "misconfiguration":
        candidates = sorted(topo.services)
        weights = [1] * len(candidates)
    elif fault_type in ("node_power_failure", "fan_failure"):
        candidates = [ne for ne, e in sorted(topo.elements.items()) if e.ne_type in POWER_FAILURE_TARGETS]
        weights = [sum(ne in topo.path_elements(sid) for sid in topo.services) for ne in candidates]
    else:
        raise ValueError(f"unknown fault type: {fault_type}")
    eligible = [(c, w) for c, w in zip(candidates, weights) if w > 0]
    return rng.choices([c for c, _ in eligible], weights=[w for _, w in eligible])[0]


def inject(topo: Topology, fault_type: str, target: str, start: datetime, rng: random.Random) -> FaultEffect:
    if fault_type not in FAULT_MODELS:
        raise ValueError(f"unknown fault type: {fault_type}")
    return FAULT_MODELS[fault_type](topo, target, start, rng)


@lru_cache(maxsize=1)
def implemented_fault_types() -> tuple[str, ...]:
    """The fault types that no longer raise NotImplementedError, found by trying each one."""
    topo, done = build_topology(0), []
    for fault_type in FAULT_TYPES:
        rng = random.Random(0)
        try:
            inject(topo, fault_type, pick_target(topo, fault_type, rng), datetime(2026, 1, 1), rng)
        except NotImplementedError:
            continue
        done.append(fault_type)
    return tuple(done)


# --- Fault models ----------------------------------------------------------------


def fibre_cut(topo: Topology, link_id: str, start: datetime, rng: random.Random) -> FaultEffect:
    link = topo.links[link_id]
    if link.medium != "fibre":
        raise ValueError(f"{link_id} is {link.medium}, not fibre")
    effect = FaultEffect(RootCause("link", link_id, "fibre_cut"), start, down_links={link_id})
    _consequences(topo, effect)

    # Root alarms: loss of signal on both ends of the cut fibre.
    for port_id in (link.a_port, link.b_port):
        ne_id = topo.ports[port_id].ne_id
        _raise(effect, ne_id, port_id, start + _jitter(rng, 0, 2), "critical", "communications",
               "loss_of_signal", f"Loss of signal on {port_id} (link {link_id})", "root")

    _symptom_alarms(topo, effect, rng)
    return effect


def node_power_failure(topo: Topology, ne_id: str, start: datetime, rng: random.Random) -> FaultEffect:
    effect = FaultEffect(RootCause("network_element", ne_id, "node_power_failure"), start,
                         down_nes={ne_id})
    effect.down_links = set(topo.links_of(ne_id))
    _consequences(topo, effect)

    # Root alarm: the dying gasp. Delivered even though the element is going down.
    _raise(effect, ne_id, None, start, "critical", "equipment", "power_problem",
           f"Dying gasp: {ne_id} lost input power", "root", always_delivered=True)

    # Neighbours see loss of signal on the port that faces the dead element.
    for lid in topo.links_of(ne_id):
        a, b = topo.link_ends(lid)
        nbr = b if a == ne_id else a
        port_id = topo.port_facing(lid, nbr)
        _raise(effect, nbr, port_id, start + _jitter(rng, 0, 3), "critical", "communications",
               "loss_of_signal", f"Loss of signal on {port_id} (link {lid})", "symptom")

    _symptom_alarms(topo, effect, rng)
    return effect


# --- Day 4 fault models: yours to write ------------------------------------------------
#
# What they share:
# * ``impacted_services`` means services the fault *touches*: down, flapping or
#   degraded. Sorted, never empty.
# * Build alarms with ``_raise`` (it drops what an isolated element could not
#   send) and take every random number from ``rng``.
# * Descriptions are what the agent reads. Say what the equipment noticed
#   ("Temperature 78 C on AGG101"), never the fault type.
# * Every alarm falls between ``effect.start`` and ``effect.end``.
# * ``service_degraded`` alarms: severity ``warning``, event type
#   ``quality_of_service``, on the service's ``head_ne``, no port, and a
#   description that starts "Service <id> " like the service_unavailable ones.


def laser_degradation(topo: Topology, port_id: str, start: datetime, rng: random.Random) -> FaultEffect:
    """The laser in ``port_id`` slowly loses power until the far end sees nothing.

    Contract:
    * root cause: entity type ``port``, the port with the bad laser. The alarms
      come from the *far* end of the link, which is what makes this one tricky;
    * ``outage_start`` 2 to 6 hours after ``start``; ``observe_for`` runs at
      least 30 minutes past it; ``down_links`` is the port's link, so
      ``_consequences`` and ``_symptom_alarms`` do the outage for you (when the
      light is gone both ends shut down, so both ports go dark);
    * root alarms: one ``signal_degraded`` (minor, communications) on the far
      port before the outage, then ``loss_of_signal`` (critical) on the far
      port at the outage;
    * symptom: ``loss_of_signal`` on ``port_id`` itself at the outage, plus the
      usual ones from ``_symptom_alarms``;
    * KPIs, sliding from ``start`` to the outage: ``tx_power_dbm`` on
      ``port_id`` down by 3 dB or more, ``rx_power_dbm`` on the far port down by
      6 dB or more, ``ber`` on the far port up to 1e-6 or more.
    """
    raise NotImplementedError("faults.laser_degradation: yours to write")


def fan_failure(topo: Topology, ne_id: str, start: datetime, rng: random.Random) -> FaultEffect:
    """A fan stops; the element heats up, a card resets and its links blink.

    Contract:
    * root cause: entity type ``network_element``. Nothing is down or
      unreachable at the end. Impacted: every service through the element;
    * root alarm: one ``high_temperature`` (major, environmental) on the
      element, no port, at least 10 minutes after ``start``, still active;
    * symptoms: one or more ``card_reset`` (equipment) on the element; from the
      first reset on, one or more ``loss_of_signal`` on neighbours' ports facing
      the element, each cleared within 2 minutes;
    * KPI: ``temperature_c`` climbs to 75 or more, and is still under 65 five to
      ten minutes after ``start``. Give ``observe_for`` time for that.
    """
    raise NotImplementedError("faults.fan_failure: yours to write")


def link_flapping(topo: Topology, link_id: str, start: datetime, rng: random.Random) -> FaultEffect:
    """A link keeps dropping and coming back.

    Contract:
    * root cause: entity type ``link``. It is up at the end, so nothing is in
      the ``down_*`` sets. Impacted: every service over the link;
    * root alarms: at least three ``loss_of_signal`` on *each* end, all cleared,
      each cleared before the next is raised;
    * symptoms: one ``service_degraded`` per impacted service, still active. So
      ``list_active_alarms`` shows only these, and the cause is in the history;
    * KPI: ``packet_loss_pct`` on both ports spikes to 5 or more, with samples
      under 1 in between.
    """
    raise NotImplementedError("faults.link_flapping: yours to write")


def congestion(topo: Topology, link_id: str, start: datetime, rng: random.Random) -> FaultEffect:
    """Too much traffic for one link. No equipment is broken, so no root alarm.

    Contract:
    * root cause: entity type ``link``; nothing down; impacted: every service
      over the link;
    * alarms: one ``service_degraded`` per impacted service, and nothing else;
    * KPIs on both ports, still so at the end: ``utilization_pct`` over 90,
      ``packet_loss_pct`` 1 or more, ``latency_ms`` at least twice its normal
      value (normal is 1 to 8).
    """
    raise NotImplementedError("faults.congestion: yours to write")


def misconfiguration(topo: Topology, service_id: str, start: datetime, rng: random.Random) -> FaultEffect:
    """One service was set up wrongly. The network under it is healthy.

    Contract:
    * root cause: entity type ``service``; nothing down; impacted: only this
      service, although others share its links. That contrast is the clue;
    * alarms: exactly one, ``service_unavailable`` (major, communications) on
      the service's ``head_ne``, as a symptom;
    * no KPI changes.
    """
    raise NotImplementedError("faults.misconfiguration: yours to write")


FAULT_MODELS: dict[str, Callable[[Topology, str, datetime, random.Random], FaultEffect]] = {
    "fibre_cut": fibre_cut,
    "node_power_failure": node_power_failure,
    "laser_degradation": laser_degradation,
    "fan_failure": fan_failure,
    "link_flapping": link_flapping,
    "congestion": congestion,
    "misconfiguration": misconfiguration,
}


# --- Shared steps ----------------------------------------------------------------------


def _consequences(topo: Topology, effect: FaultEffect) -> None:
    """Fill in unreachable elements, dark ports and impacted services from topology."""
    down_links = frozenset(effect.down_links)
    down_nes = frozenset(effect.down_nes)

    reachable = topo.reachable_from_core(down_links, down_nes)
    effect.unreachable_nes = set(topo.elements) - reachable - effect.down_nes

    # Both ends of a failed link stop receiving light.
    for lid in effect.down_links:
        link = topo.links[lid]
        effect.dark_ports.update({link.a_port, link.b_port})

    effect.impacted_services = sorted(
        sid
        for sid, svc in topo.services.items()
        if down_links.intersection(svc.path) or down_nes.intersection(topo.path_elements(sid))
    )


def _symptom_alarms(topo: Topology, effect: FaultEffect, rng: random.Random) -> None:
    """Alarms every fault produces downstream: NE unreachable, service down."""
    start = effect.outage_at
    # The NMS notices missed polls after 30-90 s. It raises these itself, so
    # they are always delivered (they describe the unreachable element).
    for ne_id in sorted(effect.unreachable_nes | effect.down_nes):
        _raise(effect, ne_id, None, start + _jitter(rng, 30, 90), "major", "communications",
               "ne_unreachable", f"{ne_id} not responding to management polling", "symptom",
               always_delivered=True)

    # The service head-end (a core router) detects the service is down.
    for sid in effect.impacted_services:
        svc = topo.services[sid]
        _raise(effect, svc.head_ne, None, start + _jitter(rng, 5, 60), "major", "communications",
               "service_unavailable", f"Service {sid} ({svc.name}) down: path unavailable", "symptom")


def _raise(
    effect: FaultEffect,
    ne_id: str,
    port_id: str | None,
    at: datetime,
    severity: str,
    event_type: str,
    probable_cause: str,
    description: str,
    role: Literal["root", "symptom"],
    always_delivered: bool = False,
    cleared_at: datetime | None = None,
) -> None:
    """Add an alarm, unless the NMS could not receive it (see module docstring)."""
    # Before the outage every element can still report.
    isolated = ne_id in effect.silent_nes and at >= effect.outage_at
    if isolated and not always_delivered:
        return
    effect.alarms.append(
        AlarmEvent(ne_id, port_id, at, severity, event_type, probable_cause, description, role,
                   cleared_at)
    )


def _jitter(rng: random.Random, low_s: float, high_s: float) -> timedelta:
    return timedelta(seconds=round(rng.uniform(low_s, high_s), 1))
