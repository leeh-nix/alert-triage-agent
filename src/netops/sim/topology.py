"""Build a synthetic three-tier telecom network (see docs/PLAN.md §6).

Shape of the network:

* **Core**: 3-4 core routers connected in a ring.
* **Aggregation**: 2-3 rings of aggregation switches / ROADMs. Each ring starts
  at one core router and ends at the next one, so every aggregation ring is
  dual-homed to the core.
* **Access**: each aggregation node serves 1-2 gNodeBs (mobile sites) and
  sometimes an OLT with 2-3 ONTs (fixed broadband / enterprise).
* **Services**: 20-40 services. Each one runs from an access element (ONT or
  gNodeB) to the nearest core router along a shortest path, stored as an
  ordered list of link IDs.

Everything is driven by one ``random.Random(seed)`` instance, never the global
``random`` module, so the same seed always produces the same network.

All names, models and customers are synthetic (``SIM-*`` models, ``Customer-NNN``).
"""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field

# --- Synthetic catalogue -----------------------------------------------------

MODELS = {
    "core_router": "SIM-CR-9000",
    "agg_switch": "SIM-AGG-400",
    "roadm": "SIM-ROADM-8",
    "olt": "SIM-OLT-16",
    "ont": "SIM-ONT-1",
    "gnodeb": "SIM-GNB-5",
}
SW_VERSIONS = ["4.2.1", "4.2.3", "4.3.0", "5.0.2"]
REGIONS = ["north", "south", "east"]  # one per aggregation ring
PORT_TYPE_FOR_MEDIUM = {"fibre": "optical", "microwave": "radio", "copper": "ethernet"}


# --- Data classes --------------------------------------------------------------
# Plain dataclasses (not Pydantic) because these objects never cross a trust
# boundary: they are built and used inside the simulator only.


@dataclass(frozen=True)
class NetworkElement:
    ne_id: str
    name: str
    ne_type: str
    site: str
    region: str
    model: str
    sw_version: str


@dataclass(frozen=True)
class Port:
    port_id: str
    ne_id: str
    port_type: str


@dataclass(frozen=True)
class Link:
    link_id: str
    a_port: str
    b_port: str
    medium: str
    capacity_gbps: float
    length_km: float


@dataclass(frozen=True)
class Service:
    service_id: str
    name: str
    customer: str
    service_type: str
    priority: str
    access_ne: str          # where the service starts (ONT or gNodeB)
    head_ne: str            # core router where the service terminates
    path: tuple[str, ...]   # link IDs from access_ne to head_ne, in order


@dataclass
class Topology:
    elements: dict[str, NetworkElement] = field(default_factory=dict)
    ports: dict[str, Port] = field(default_factory=dict)
    links: dict[str, Link] = field(default_factory=dict)
    services: dict[str, Service] = field(default_factory=dict)

    # -- graph helpers (used by the fault models and tests) --

    def link_ends(self, link_id: str) -> tuple[str, str]:
        """The two network elements a link connects."""
        link = self.links[link_id]
        return self.ports[link.a_port].ne_id, self.ports[link.b_port].ne_id

    def links_of(self, ne_id: str) -> list[str]:
        """IDs of all links that touch an element, sorted."""
        return sorted(lid for lid in self.links if ne_id in self.link_ends(lid))

    def port_facing(self, link_id: str, ne_id: str) -> str:
        """The port of ``link_id`` that sits on ``ne_id``."""
        link = self.links[link_id]
        return link.a_port if self.ports[link.a_port].ne_id == ne_id else link.b_port

    def adjacency(
        self,
        down_links: frozenset[str] = frozenset(),
        down_nes: frozenset[str] = frozenset(),
    ) -> dict[str, list[tuple[str, str]]]:
        """``{ne_id: [(neighbour_ne_id, link_id), ...]}`` ignoring failed links/elements.

        Neighbour lists are sorted so graph searches are deterministic.
        """
        adj: dict[str, list[tuple[str, str]]] = {
            ne: [] for ne in self.elements if ne not in down_nes
        }
        for lid in self.links:
            if lid in down_links:
                continue
            a, b = self.link_ends(lid)
            if a in down_nes or b in down_nes:
                continue
            adj[a].append((b, lid))
            adj[b].append((a, lid))
        for neighbours in adj.values():
            neighbours.sort()
        return adj

    def core_routers(self) -> list[str]:
        return sorted(ne for ne, e in self.elements.items() if e.ne_type == "core_router")

    def reachable_from_core(
        self,
        down_links: frozenset[str] = frozenset(),
        down_nes: frozenset[str] = frozenset(),
    ) -> set[str]:
        """Elements the NMS can still reach (management traffic enters at the core)."""
        adj = self.adjacency(down_links, down_nes)
        start = [c for c in self.core_routers() if c not in down_nes]
        seen = set(start)
        queue = deque(start)
        while queue:
            ne = queue.popleft()
            for nbr, _ in adj[ne]:
                if nbr not in seen:
                    seen.add(nbr)
                    queue.append(nbr)
        return seen

    def path_elements(self, service_id: str) -> set[str]:
        """Every element a service passes through, endpoints included."""
        nes: set[str] = set()
        for lid in self.services[service_id].path:
            nes.update(self.link_ends(lid))
        return nes


# --- Builder -----------------------------------------------------------------


class _Builder:
    """Keeps counters for IDs so the generator code below stays readable."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.topo = Topology()
        self._port_count: dict[str, int] = {}
        self._link_count = 0
        self._site_count = 0

    def add_element(self, ne_id: str, ne_type: str, region: str, site: str | None = None) -> str:
        if site is None:
            self._site_count += 1
            site = f"SITE-{self._site_count:03d}"
        self.topo.elements[ne_id] = NetworkElement(
            ne_id=ne_id,
            name=f"{ne_type}-{ne_id.lower()}",
            ne_type=ne_type,
            site=site,
            region=region,
            model=MODELS[ne_type],
            sw_version=self.rng.choice(SW_VERSIONS),
        )
        return ne_id

    def _new_port(self, ne_id: str, medium: str) -> str:
        n = self._port_count.get(ne_id, 0) + 1
        self._port_count[ne_id] = n
        port_id = f"{ne_id}-P{n:02d}"
        self.topo.ports[port_id] = Port(port_id, ne_id, PORT_TYPE_FOR_MEDIUM[medium])
        return port_id

    def connect(self, a: str, b: str, medium: str, capacity_gbps: float, km: tuple[float, float]) -> str:
        self._link_count += 1
        link_id = f"L{self._link_count:03d}"
        self.topo.links[link_id] = Link(
            link_id=link_id,
            a_port=self._new_port(a, medium),
            b_port=self._new_port(b, medium),
            medium=medium,
            capacity_gbps=capacity_gbps,
            length_km=round(self.rng.uniform(*km), 1),
        )
        return link_id


def build_topology(seed: int) -> Topology:
    """Generate a network. Same seed, same network."""
    rng = random.Random(seed)
    b = _Builder(rng)

    # Core ring.
    n_core = rng.randint(3, 4)
    cores = [b.add_element(f"CR{i:02d}", "core_router", "core") for i in range(1, n_core + 1)]
    for i, cr in enumerate(cores):
        b.connect(cr, cores[(i + 1) % n_core], "fibre", 400.0, (20, 80))

    # Aggregation rings, each dual-homed between two adjacent core routers.
    access_endpoints: list[str] = []
    n_rings = rng.randint(2, 3)
    for r in range(n_rings):
        region = REGIONS[r]
        home_a, home_b = cores[r % n_core], cores[(r + 1) % n_core]
        ring = []
        # Fewer rings means longer rings, keeping the network at roughly 40-80 elements.
        ring_size = rng.randint(5, 6) if n_rings == 2 else rng.randint(3, 4)
        for j in range(1, ring_size + 1):
            ne_type = rng.choice(["agg_switch", "roadm"])
            prefix = "AGG" if ne_type == "agg_switch" else "RDM"
            ring.append(b.add_element(f"{prefix}{r + 1}{j:02d}", ne_type, region))
        chain = [home_a, *ring, home_b]
        for x, y in zip(chain, chain[1:]):
            b.connect(x, y, "fibre", 100.0, (5, 40))

        # Access tier hanging off each aggregation node.
        for agg in ring:
            site = b.topo.elements[agg].site
            for k in range(1, rng.randint(1, 2) + 1):
                gnb = b.add_element(f"GNB{agg[3:]}{k}", "gnodeb", region)
                medium = rng.choices(["microwave", "fibre"], weights=[6, 4])[0]
                b.connect(agg, gnb, medium, 10.0, (1, 15))
                access_endpoints.append(gnb)
            if rng.random() < 0.7:
                olt = b.add_element(f"OLT{agg[3:]}", "olt", region, site=site)
                b.connect(agg, olt, "fibre", 10.0, (0.1, 2))
                for k in range(1, rng.randint(2, 3) + 1):
                    ont = b.add_element(f"ONT{agg[3:]}{k}", "ont", region)
                    b.connect(olt, ont, "fibre", 1.0, (0.5, 10))
                    access_endpoints.append(ont)

    _add_services(b.topo, rng, sorted(access_endpoints))
    return b.topo


def _shortest_path_to_core(topo: Topology, start: str) -> tuple[str, list[str]]:
    """BFS from ``start`` to the nearest core router. Returns (core_id, link_ids)."""
    adj = topo.adjacency()
    cores = set(topo.core_routers())
    came_from: dict[str, tuple[str, str] | None] = {start: None}
    queue = deque([start])
    while queue:
        ne = queue.popleft()
        if ne in cores:
            core = ne
            links: list[str] = []
            step = came_from[ne]
            while step is not None:       # walk back to the start
                prev, lid = step
                links.append(lid)
                step = came_from[prev]
            links.reverse()
            return core, links
        for nbr, lid in adj[ne]:
            if nbr not in came_from:
                came_from[nbr] = (ne, lid)
                queue.append(nbr)
    raise ValueError(f"{start} cannot reach the core")


def _add_services(topo: Topology, rng: random.Random, endpoints: list[str]) -> None:
    n_services = rng.randint(20, 40)
    # Every endpoint gets one service first; extra services reuse endpoints.
    chosen = rng.sample(endpoints, k=min(n_services, len(endpoints)))
    while len(chosen) < n_services:
        chosen.append(rng.choice(endpoints))

    for i, access in enumerate(chosen, start=1):
        head, path = _shortest_path_to_core(topo, access)
        if topo.elements[access].ne_type == "gnodeb":
            service_type, customer = "mobile_backhaul", "Internal-Mobile"
        else:
            service_type = rng.choice(["broadband", "enterprise_l2vpn"])
            customer = f"Customer-{rng.randint(1, 999):03d}"
        sid = f"SVC{i:03d}"
        topo.services[sid] = Service(
            service_id=sid,
            name=f"{service_type}-{access.lower()}-{i}",
            customer=customer,
            service_type=service_type,
            priority=rng.choices(["gold", "silver", "bronze"], weights=[2, 3, 5])[0],
            access_ne=access,
            head_ne=head,
            path=tuple(path),
        )
