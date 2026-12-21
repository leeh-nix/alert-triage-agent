"""Tools the agent uses to query the simulated NMS (docs/PLAN.md §7).

Each tool is a plain function ``tool(conn, params) -> OutputModel``: it takes a
SQLite connection and a validated Pydantic input model, so it can be unit
tested without MCP. ``netops.mcp_server`` wraps these functions for MCP.
"""
