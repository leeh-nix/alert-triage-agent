import sqlite3

import pytest

from netops.db.store import connect_readonly, init_db

TABLES = {"network_elements", "ports", "links", "services", "service_hops", "alarms", "kpis", "tickets"}


def test_schema_creates_all_tables(tmp_path):
    conn = init_db(tmp_path / "nms.db")
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert TABLES <= names


def test_readonly_connection_rejects_writes(tmp_path):
    db = tmp_path / "nms.db"
    init_db(db).close()
    ro = connect_readonly(db)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute(
            "INSERT INTO tickets VALUES ('T1','2026-01-01T00:00:00Z','t','x','s','open',NULL)"
        )
    assert ro.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0


def test_readonly_requires_existing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        connect_readonly(tmp_path / "missing.db")


def test_schema_rejects_unknown_severity(tmp_path):
    conn = init_db(tmp_path / "nms.db")
    conn.execute("INSERT INTO network_elements VALUES ('N1','n','core_router','S','r','m','1','up')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO alarms VALUES ('A1','N1',NULL,'2026-01-01T00:00:00Z',NULL,"
            "'catastrophic','equipment','power_problem','x')"
        )
