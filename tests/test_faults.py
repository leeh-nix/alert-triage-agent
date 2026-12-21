import random
from datetime import datetime, timezone

import pytest

from netops.sim.faults import fibre_cut, node_power_failure, pick_target
from netops.sim.topology import build_topology

T0 = datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc)
SEEDS = range(20)


def roots(effect):
    return [a for a in effect.alarms if a.role == "root"]


@pytest.mark.parametrize("seed", SEEDS)
def test_fibre_cut(seed):
    topo = build_topology(seed)
    rng = random.Random(seed)
    link_id = pick_target(topo, "fibre_cut", rng)
    effect = fibre_cut(topo, link_id, T0, rng)
    link = topo.links[link_id]

    # Root alarms are LOS on the cut link's own ports, from ends the NMS can still reach.
    reachable_ends = {p for p in (link.a_port, link.b_port)
                      if topo.ports[p].ne_id not in effect.unreachable_nes}
    assert {a.port_id for a in roots(effect)} == reachable_ends
    assert all(a.probable_cause == "loss_of_signal" for a in roots(effect))
    assert len(roots(effect)) >= 1  # at least the core-facing end always reports

    # Impacted services are exactly those routed over the link.
    expected = sorted(s for s, svc in topo.services.items() if link_id in svc.path)
    assert effect.impacted_services == expected and expected

    # One service-down alarm per impacted service.
    svc_alarms = [a for a in effect.alarms if a.probable_cause == "service_unavailable"]
    assert len(svc_alarms) == len(expected)


@pytest.mark.parametrize("seed", SEEDS)
def test_node_power_failure(seed):
    topo = build_topology(seed)
    rng = random.Random(seed)
    ne_id = pick_target(topo, "node_power_failure", rng)
    effect = node_power_failure(topo, ne_id, T0, rng)

    [root] = roots(effect)
    assert (root.ne_id, root.probable_cause, root.raised_at) == (ne_id, "power_problem", T0)

    # Every reachable neighbour reports LOS on the port facing the dead element.
    for lid in topo.links_of(ne_id):
        a, b = topo.link_ends(lid)
        nbr = b if a == ne_id else a
        los = [x for x in effect.alarms if x.port_id == topo.port_facing(lid, nbr)]
        assert len(los) == (0 if nbr in effect.unreachable_nes else 1)

    expected = sorted(s for s in topo.services if ne_id in topo.path_elements(s))
    assert effect.impacted_services == expected and expected


def test_no_alarm_from_isolated_element_except_dying_gasp_and_nms():
    for seed in SEEDS:
        topo = build_topology(seed)
        rng = random.Random(seed)
        effect = node_power_failure(topo, pick_target(topo, "node_power_failure", rng), T0, rng)
        for a in effect.alarms:
            if a.ne_id in effect.silent_nes:
                assert a.probable_cause in {"power_problem", "ne_unreachable"}


def test_cut_access_uplink_isolates_downstream():
    topo = build_topology(3)
    olt = next(ne for ne, e in topo.elements.items() if e.ne_type == "olt")
    uplink = next(lid for lid in topo.links_of(olt)
                  if topo.elements[[n for n in topo.link_ends(lid) if n != olt][0]].ne_type != "ont")
    effect = fibre_cut(topo, uplink, T0, random.Random(0))
    onts = {n for lid in topo.links_of(olt) for n in topo.link_ends(lid)} - {olt}
    onts = {n for n in onts if topo.elements[n].ne_type == "ont"}
    assert {olt} | onts <= effect.unreachable_nes
