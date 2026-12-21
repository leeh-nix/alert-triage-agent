"""SQLite connections for the simulated NMS.

Two kinds of connection, on purpose:

* ``connect_readonly`` is what every read tool will use. It opens the file with
  SQLite's ``mode=ro`` URI flag, so the *database engine* refuses writes, and
  also sets ``PRAGMA query_only`` as a second layer. Even if a bug or a
  prompt-injected argument reached a read tool, it could not change data.
* ``connect_readwrite`` is used only by the simulator (to build scenarios) and,
  later, by write tools behind the approval gate.
"""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path


def _schema_sql() -> str:
    return resources.files("netops.db").joinpath("schema.sql").read_text(encoding="utf-8")


def connect_readwrite(db_path: str | Path) -> sqlite3.Connection:
    """Open (creating if needed) a database for writing."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def connect_readonly(db_path: str | Path) -> sqlite3.Connection:
    """Open an existing database so that any write raises ``sqlite3.OperationalError``."""
    path = Path(db_path).resolve()
    if not path.exists():
        # mode=ro would fail anyway, but this message is clearer.
        raise FileNotFoundError(path)
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def init_db(db_path: str | Path) -> sqlite3.Connection:
    """Create a fresh database with the NMS schema and return a read-write connection.

    An existing file is replaced so that a scenario database never mixes two runs.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = connect_readwrite(path)
    conn.executescript(_schema_sql())
    return conn
