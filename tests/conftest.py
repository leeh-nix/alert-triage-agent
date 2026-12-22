"""Shared fixtures for the tool tests.

``tiny_db`` is a hand-built five-element network, small enough that every
expected answer can be checked by eye:

    ONT1 --L3-- OLT1 --L2 (down)-- AGG1 --L1-- CR1
                                    |
    GNB1 ----------L4---------------+

    SVC1 (gold):   ONT1 -> CR1 over L3, L2, L1
    SVC2 (silver): GNB1 -> CR1 over L4, L1

The NMS clock ("now") is 10:30, the newest KPI sample.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from netops.db.store import connect_readonly, init_db

T0 = datetime(2026, 1, 15, 8, 0, tzinfo=timezone.utc)
NOW = "2026-01-15T10:30:00Z"


def _ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_tiny_db(path):
    conn = init_db(path)
    conn.executemany("INSERT INTO network_elements VALUES (?,?,?,?,?,?,?,?)", [
        ("CR1", "core-1", "core_router", "SITE-1", "core", "SIM-CR-9000", "5.0.2", "up"),
        ("AGG1", "agg-1", "agg_switch", "SITE-2", "north", "SIM-AGG-400", "4.2.1", "up"),
        ("OLT1", "olt-1", "olt", "SITE-3", "north", "SIM-OLT-16", "4.2.1", "unreachable"),
        ("ONT1", "ont-1", "ont", "SITE-4", "north", "SIM-ONT-1", "4.2.1", "unreachable"),
        ("GNB1", "gnb-1", "gnodeb", "SITE-5", "north", "SIM-GNB-5", "4.3.0", "up"),
    ])
    conn.executemany("INSERT INTO ports VALUES (?,?,?,?,?)", [
        ("CR1-P1", "CR1", "optical", "up", "up"),
        ("AGG1-P1", "AGG1", "optical", "up", "up"),
        ("AGG1-P2", "AGG1", "optical", "up", "down"),
        ("AGG1-P3", "AGG1", "optical", "up", "up"),
        ("AGG1-P9", "AGG1", "ethernet", "up", "up"),  # spare port, no link
        ("OLT1-P1", "OLT1", "optical", "up", "down"),
        ("OLT1-P2", "OLT1", "optical", "up", "up"),
        ("ONT1-P1", "ONT1", "optical", "up", "up"),
        ("GNB1-P1", "GNB1", "optical", "up", "up"),
    ])
    conn.executemany("INSERT INTO links VALUES (?,?,?,?,?,?,?)", [
        ("L1", "CR1-P1", "AGG1-P1", "fibre", 100.0, 12.5, "up"),
        ("L2", "AGG1-P2", "OLT1-P1", "fibre", 10.0, 3.0, "down"),
        ("L3", "OLT1-P2", "ONT1-P1", "fibre", 1.0, 0.4, "up"),
        ("L4", "GNB1-P1", "AGG1-P3", "fibre", 10.0, 2.2, "up"),
    ])
    conn.executemany("INSERT INTO services VALUES (?,?,?,?,?)", [
        ("SVC1", "l2vpn-ont1", "Customer-001", "enterprise_l2vpn", "gold"),
        ("SVC2", "mobile-gnb1", "Customer-002", "mobile_backhaul", "silver"),
    ])
    conn.executemany("INSERT INTO service_hops VALUES (?,?,?)", [
        ("SVC1", 0, "L3"), ("SVC1", 1, "L2"), ("SVC1", 2, "L1"),
        ("SVC2", 0, "L4"), ("SVC2", 1, "L1"),
    ])
    conn.executemany("INSERT INTO alarms VALUES (?,?,?,?,?,?,?,?,?)", [
        ("ALM1", "GNB1", None, "2026-01-15T08:00:00Z", "2026-01-15T08:30:00Z", "warning",
         "environmental", "high_temperature", "Temperature high on GNB1"),
        ("ALM2", "GNB1", None, "2026-01-15T09:50:00Z", None, "minor",
         "processing", "cpu_high", "CPU high on GNB1"),
        ("ALM3", "AGG1", "AGG1-P2", "2026-01-15T10:00:00Z", None, "critical",
         "communications", "loss_of_signal", "Loss of signal on AGG1-P2 (link L2)"),
        ("ALM4", "ONT1", None, "2026-01-15T10:00:40Z", None, "major",
         "communications", "ne_unreachable", "ONT1 not responding to management polling"),
        ("ALM5", "CR1", None, "2026-01-15T10:01:00Z", None, "major",
         "quality_of_service", "service_unavailable", "Service SVC1 down: path unavailable"),
    ])
    rows = []
    for i in range(31):  # 08:00 .. 10:30 every 5 minutes
        t = T0 + timedelta(minutes=5 * i)
        rx = -10.0 if t < datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc) else -40.0
        rows.append(("AGG1", "AGG1-P2", _ts(t), "rx_power_dbm", rx))
        rows.append(("CR1", None, _ts(t), "cpu_pct", float(i)))
        if t <= datetime(2026, 1, 15, 9, 55, tzinfo=timezone.utc):
            rows.append(("ONT1", None, _ts(t), "cpu_pct", 20.0))  # goes silent after 09:55
    conn.executemany("INSERT INTO kpis VALUES (?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


@pytest.fixture
def tiny_db(tmp_path):
    path = tmp_path / "tiny.db"
    build_tiny_db(path)
    return path


@pytest.fixture
def ro(tiny_db):
    """A read-only connection, as the tools get in production."""
    conn = connect_readonly(tiny_db)
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def word_index():
    from fakes import WordCountEmbedder
    from netops.rag.retrieve import build_local_index
    return build_local_index(WordCountEmbedder())


@pytest.fixture(autouse=True)
def runbook_search_without_a_model(monkeypatch, word_index):
    """No test loads the embedding model by accident. test_runbooks.py loads it on purpose."""
    monkeypatch.setattr("netops.tools.runbooks.open_index", lambda: word_index)
