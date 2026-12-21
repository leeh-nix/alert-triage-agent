from collections import Counter

import pytest

from netops.sim.topology import MODELS, build_topology

SEEDS = range(30)


def test_same_seed_same_network():
    a, b = build_topology(42), build_topology(42)
    assert a.elements == b.elements and a.links == b.links and a.services == b.services


def test_different_seeds_differ():
    assert build_topology(1).links != build_topology(2).links


@pytest.mark.parametrize("seed", SEEDS)
def test_size_and_tiers(seed):
    topo = build_topology(seed)
    assert 35 <= len(topo.elements) <= 80
    assert 20 <= len(topo.services) <= 40
    types = Counter(e.ne_type for e in topo.elements.values())
    assert 3 <= types["core_router"] <= 4
    assert types["agg_switch"] + types["roadm"] >= 6
    assert types["gnodeb"] > 0


@pytest.mark.parametrize("seed", SEEDS)
def test_network_is_connected(seed):
    topo = build_topology(seed)
    assert topo.reachable_from_core() == set(topo.elements)


@pytest.mark.parametrize("seed", SEEDS)
def test_service_paths_run_from_access_to_core(seed):
    topo = build_topology(seed)
    for svc in topo.services.values():
        assert topo.elements[svc.access_ne].ne_type in {"ont", "gnodeb"}
        assert topo.elements[svc.head_ne].ne_type == "core_router"
        # Each hop must start where the previous one ended.
        here = svc.access_ne
        for lid in svc.path:
            a, b = topo.link_ends(lid)
            assert here in (a, b), f"{svc.service_id} path broken at {lid}"
            here = b if here == a else a
        assert here == svc.head_ne


def test_every_port_belongs_to_exactly_one_link():
    topo = build_topology(5)
    used = Counter(p for link in topo.links.values() for p in (link.a_port, link.b_port))
    assert set(used) == set(topo.ports)
    assert set(used.values()) == {1}


def test_only_synthetic_models():
    topo = build_topology(0)
    assert {e.model for e in topo.elements.values()} <= set(MODELS.values())
    assert all(m.startswith("SIM-") for m in MODELS.values())
