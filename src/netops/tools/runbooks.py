"""Runbook search: the agent's way into ``data/runbooks/`` (docs/PLAN.md §9)."""

from __future__ import annotations

import logging
import sqlite3

from netops.rag.retrieve import open_index
from netops.tools.schemas import RunbookResults, SearchRunbooksInput

log = logging.getLogger(__name__)


def search_runbooks(conn: sqlite3.Connection, params: SearchRunbooksInput) -> RunbookResults:
    """Search the operations runbooks by meaning; returns the top-k sections with their source file and heading.

    Use it once you know or suspect the fault, to find how to confirm and fix it.
    """
    # conn is unused: runbooks live in Qdrant, not in the NMS database. The
    # parameter keeps every read tool's signature the same.
    try:
        results = open_index().search(params.query, params.k)
    except Exception as exc:  # not installed, model not downloaded, Qdrant down...
        # A triage without runbooks is still worth having, so answer with a
        # note instead of failing, and leave the full story in the server log.
        log.warning("runbook search failed", exc_info=True)
        return RunbookResults(query=params.query, results=[],
                              note=f"Runbook search is unavailable: {exc}. Leave runbook_steps empty.")
    return RunbookResults(query=params.query, results=results)
