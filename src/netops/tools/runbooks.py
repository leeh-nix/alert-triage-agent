"""Runbook search. A stub until Day 4, when RAG over data/runbooks/ arrives (PLAN §9).

It is registered now so the tool list, and the agent's prompt, are stable
from Day 3. It returns no results and a note saying why, rather than
inventing runbook text.
"""

from __future__ import annotations

import sqlite3

from netops.tools.schemas import RunbookResults, SearchRunbooksInput

STUB_NOTE = "Runbook search is not available yet; no runbooks are indexed."


def search_runbooks(conn: sqlite3.Connection, params: SearchRunbooksInput) -> RunbookResults:
    """Search the operations runbooks; returns the top-k chunks with their source file and heading."""
    # conn is unused: runbooks will live in Qdrant, not the NMS database. The
    # parameter keeps every read tool's signature the same.
    return RunbookResults(query=params.query, results=[], note=STUB_NOTE)
