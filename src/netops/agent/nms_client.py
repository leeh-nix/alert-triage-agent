"""The agent's side of MCP: list the NMS tools and call them.

Written against the ``mcp`` 2.x client (``mcp.Client``), the same SDK the
server uses. ``Client`` accepts either an in-process server object (tests) or
``StdioServerParameters`` (the CLI launches ``python -m netops.mcp_server`` as
a subprocess and talks to it over stdin/stdout, as in production).

Why not ``langchain-mcp-adapters`` (named in PLAN §4): every released version
(0.3.2 at the time of writing) requires ``mcp<2`` and imports
``mcp.server.fastmcp``, which 2.x removed. Our graph also does not need
LangChain tool objects: it validates arguments itself and calls one method.
See DECISIONS.md.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters

from netops.agent.llm import ToolDecl


@dataclass
class ToolResult:
    text: str        # what the model sees: compact JSON, or the error message
    is_error: bool


class NmsTools:
    """A thin wrapper over an open ``mcp.Client``."""

    def __init__(self, client: Client):
        self._client = client

    async def declarations(self) -> list[ToolDecl]:
        """Every tool the server offers, as the LLM will see it."""
        tools = (await self._client.list_tools()).tools
        return [ToolDecl(name=t.name, description=t.description or t.name, parameters=t.input_schema)
                for t in tools]

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        result = await self._client.call_tool(name, args)
        if result.is_error:
            return ToolResult(text=_content_text(result), is_error=True)
        if result.structured_content is not None:
            # Compact separators: tool output is the bulk of the prompt tokens.
            return ToolResult(text=json.dumps(result.structured_content, separators=(",", ":")),
                              is_error=False)
        return ToolResult(text=_content_text(result), is_error=False)


def _content_text(result: Any) -> str:
    return "\n".join(getattr(c, "text", "") for c in result.content) or "(no content)"


# The SDK gives the server only a minimal environment. These are the extra
# variables runbook search needs. GEMINI_API_KEY is left out on purpose: the
# server has no use for it.
SERVER_ENV = ("QDRANT_URL", "NETOPS_RUNBOOKS", "HF_HOME", "HF_HUB_OFFLINE", "HTTPS_PROXY", "HTTP_PROXY",
              "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")


def stdio_params(db_path: str | Path, writes: bool = False) -> StdioServerParameters:
    """How to launch the NMS server for one scenario database."""
    args = ["-m", "netops.mcp_server", "--db", str(Path(db_path).resolve())]
    return StdioServerParameters(command=sys.executable, args=[*args, "--writes"] if writes else args,
                                 env={k: os.environ[k] for k in SERVER_ENV if k in os.environ})


@asynccontextmanager
async def connect_nms(target: Any, writes: bool = False) -> AsyncIterator[NmsTools]:
    """Open an MCP session. ``target``: a DB path (stdio) or an in-process server.

    ``writes`` picks the write tools instead of the read tools (stdio only; an
    in-process server was already built one way or the other).
    """
    if isinstance(target, (str, Path)):
        target = stdio_params(target, writes)
    async with Client(target) as client:
        yield NmsTools(client)
