"""Fault models: turn one injected fault into an alarm cascade and network state.

Day 1 covers two fault types (docs/PLAN.md §6):

* ``fibre_cut``: a fibre link breaks.
* ``node_power_failure``: a network element loses power.

Every fault goes through the same three steps, which keeps the two models small
and makes new fault types (Day 4) cheap to add:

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

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from netops.sim.topology import Topology

FAULT_TYPES = ("fibre_cut", "node_power_failure")

# Element types a power failure can hit on Day 1. Core routers are excluded
# because they raise the service-down alarms (they are the service head-ends);
# ONTs are excluded because a single customer box going dark is not an
# interesting triage problem.
POWER_FAILURE_TARGETS = ("agg_switch", "roadm", "olt", "gnodeb")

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
    role: Literal["root", "symptom"]  # ground truth only, never stored in the NMS DB


@dataclass(frozen=True)
class RootCause:
    entity_type: Literal["network_element", "port", "link", "service"]
    entity_id: str
    fault_type: str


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

    @property
    def silent_nes(self) -> set[str]:
        """Elements that stop reporting KPIs after the fault starts."""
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
    if fault_type == "fibre_cut":
        candidates = [lid for lid, link in sorted(topo.links.items()) if link.medium == "fibre"]
        weights = [sum(lid in s.path for s in topo.services.values()) for lid in candidates]
    elif fault_type == "node_power_failure":
        candidates = [ne for ne, e in sorted(topo.elements.items()) if e.ne_type in POWER_FAILURE_TARGETS]
        weights = [sum(ne in topo.path_elements(sid) for sid in topo.services) for ne in candidates]
    else:
        raise ValueError(f"unknown fault type: {fault_type}")
    eligible = [(c, w) for c, w in zip(candidates, weights) if w > 0]
    return rng.choices([c for c, _ in eligible], weights=[w for _, w in eligible])[0]


def inject(topo: Topology, fault_type: str, target: str, start: datetime, rng: random.Random) -> FaultEffect:
    if fault_type == "fibre_cut":
        return fibre_cut(topo, target, start, rng)
    if fault_type == "node_power_failure":
        return node_power_failure(topo, target, start, rng)
    raise ValueError(f"unknown fault type: {fault_type}")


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
    start = effect.start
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
) -> None:
    """Add an alarm, unless the NMS could not receive it (see module docstring)."""
    isolated = ne_id in effect.unreachable_nes or ne_id in effect.down_nes
    if isolated and not always_delivered:
        return
    effect.alarms.append(
        AlarmEvent(ne_id, port_id, at, severity, event_type, probable_cause, description, role)
    )


def _jitter(rng: random.Random, low_s: float, high_s: float) -> timedelta:
    return timedelta(seconds=round(rng.uniform(low_s, high_s), 1))
