import pytest

from netops.tools.errors import NotFoundError
from netops.tools.inventory import get_network_element
from netops.tools.schemas import GetLinkInput, GetNeighborsInput, GetNetworkElementInput
from netops.tools.topology import get_link, get_neighbors


def test_network_element_with_ports_and_links(ro):
    out = get_network_element(ro, GetNetworkElementInput(ne_id="AGG1"))
    assert (out.ne_type, out.site, out.status, out.model) == ("agg_switch", "SITE-2", "up", "SIM-AGG-400")
    assert [(p.port_id, p.link_id, p.oper_status) for p in out.ports] == [
        ("AGG1-P1", "L1", "up"), ("AGG1-P2", "L2", "down"), ("AGG1-P3", "L4", "up"), ("AGG1-P9", None, "up"),
    ]
    assert out.active_alarm_count == 1


def test_network_element_ignores_cleared_alarms(ro):
    assert get_network_element(ro, GetNetworkElementInput(ne_id="GNB1")).active_alarm_count == 1


def test_network_element_unknown(ro):
    with pytest.raises(NotFoundError, match="network element"):
        get_network_element(ro, GetNetworkElementInput(ne_id="NOPE"))


def test_neighbors_depth_one(ro):
    out = get_neighbors(ro, GetNeighborsInput(ne_id="AGG1"))
    assert [(n.ne_id, n.distance) for n in out.neighbors] == [("CR1", 1), ("GNB1", 1), ("OLT1", 1)]
    assert [l.link_id for l in out.links] == ["L1", "L2", "L4"]
    assert not out.truncated


def test_neighbors_depth_two_reports_shortest_distance(ro):
    out = get_neighbors(ro, GetNeighborsInput(ne_id="OLT1", depth=2))
    assert [(n.ne_id, n.distance) for n in out.neighbors] == [
        ("AGG1", 1), ("ONT1", 1), ("CR1", 2), ("GNB1", 2),
    ]
    assert {l.link_id for l in out.links} == {"L1", "L2", "L3", "L4"}


def test_neighbors_show_status_and_link_ends(ro):
    out = get_neighbors(ro, GetNeighborsInput(ne_id="ONT1"))
    (olt,) = out.neighbors
    assert olt.ne_id == "OLT1" and olt.status == "unreachable"
    (l3,) = out.links
    assert (l3.a_ne_id, l3.a_port, l3.b_ne_id, l3.b_port) == ("OLT1", "OLT1-P2", "ONT1", "ONT1-P1")


def test_neighbors_unknown_element(ro):
    with pytest.raises(NotFoundError):
        get_neighbors(ro, GetNeighborsInput(ne_id="NOPE"))


def test_link_detail(ro):
    out = get_link(ro, GetLinkInput(link_id="L2"))
    assert (out.a_ne_id, out.b_ne_id, out.status, out.medium) == ("AGG1", "OLT1", "down", "fibre")
    assert (out.a_port_oper_status, out.b_port_oper_status) == ("down", "down")
    assert (out.capacity_gbps, out.length_km, out.service_count) == (10.0, 3.0, 1)
    assert get_link(ro, GetLinkInput(link_id="L1")).service_count == 2


def test_link_unknown(ro):
    with pytest.raises(NotFoundError, match="link"):
        get_link(ro, GetLinkInput(link_id="L99"))
