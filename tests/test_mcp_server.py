"""The Day 2 'done when': an MCP client lists and calls every tool.

Most tests connect in-process (``Client(server)``), which runs the real MCP
request handling without a subprocess. One test goes over stdio, the way the
agent will connect on Day 3.
"""

import sys

import anyio
import pytest

from mcp import Client, MCPError, StdioServerParameters
from netops.agent import guardrails
from netops.mcp_server import build_server
from netops.tools.registry import READ_TOOLS, TOOLS_BY_NAME, WRITE_TOOLS

# One valid call per tool, against the tiny network in conftest.py.
SAMPLE_CALLS = {
    "list_active_alarms": {"severity_min": "major"},
    "get_alarm_history": {"ne_id": "GNB1", "window_minutes": 180},
    "get_network_element": {"ne_id": "AGG1"},
    "get_neighbors": {"ne_id": "AGG1", "depth": 2},
    "get_link": {"link_id": "L2"},
    "find_services_on": {"entity_id": "L1"},
    "get_service_path": {"service_id": "SVC1"},
    "get_kpi_series": {"ne_id": "AGG1", "port_id": "AGG1-P2", "metric": "rx_power_dbm"},
    "search_runbooks": {"query": "loss of signal"},
}


def run(coro_fn, *args):
    return anyio.run(coro_fn, *args)


def test_every_read_tool_has_a_sample_call():
    assert set(SAMPLE_CALLS) == {spec.name for spec in READ_TOOLS}


def test_write_tools_are_registered_and_match_the_guardrail_list():
    """The approval gate checks WRITE_TOOLS by name; a write tool missing there would slip past it."""
    assert {spec.name for spec in WRITE_TOOLS} == guardrails.WRITE_TOOLS
    assert set(TOOLS_BY_NAME) == set(SAMPLE_CALLS) | guardrails.WRITE_TOOLS


def test_the_default_server_has_no_write_tools(tiny_db):
    """Not hidden, not refused: absent. Calling one is an error and changes nothing."""
    before = tiny_db.read_bytes()

    async def go():
        async with Client(build_server(tiny_db)) as client:
            return await client.call_tool("acknowledge_alarms", {"alarm_ids": ["ALM3"], "approved_by": "x"})

    try:
        assert run(go).is_error
    except MCPError:
        pass  # the SDK may answer an unknown tool with a protocol error instead
    assert tiny_db.read_bytes() == before


def test_the_write_server_has_only_write_tools_marked_as_not_read_only(tiny_db):
    async def go():
        async with Client(build_server(tiny_db, writes=True)) as client:
            tools = (await client.list_tools()).tools
            result = await client.call_tool("acknowledge_alarms", {"alarm_ids": ["ALM3"], "approved_by": "dana"})
            return tools, result

    tools, result = run(go)
    assert {t.name for t in tools} == guardrails.WRITE_TOOLS
    assert all(t.annotations.read_only_hint is False for t in tools)
    assert result.structured_content["acknowledged"] == ["ALM3"]


def test_lists_every_tool_as_read_only(tiny_db):
    async def go():
        async with Client(build_server(tiny_db)) as client:
            return (await client.list_tools()).tools

    tools = run(go)
    assert [t.name for t in tools] == [spec.name for spec in READ_TOOLS]
    for t in tools:
        assert t.description and t.output_schema
        assert t.annotations.read_only_hint is True and t.annotations.destructive_hint is False


@pytest.mark.parametrize("spec", READ_TOOLS, ids=lambda s: s.name)
def test_advertised_input_schema_matches_pydantic_model(tiny_db, spec):
    """One source of truth: the MCP schema has the same arguments, bounds and required set as the model."""
    async def go():
        async with Client(build_server(tiny_db)) as client:
            return {t.name: t for t in (await client.list_tools()).tools}[spec.name]

    advertised = run(go).input_schema
    expected = spec.input_model.model_json_schema()
    assert advertised["properties"].keys() == expected["properties"].keys()
    assert set(advertised.get("required", [])) == set(expected.get("required", []))
    for name, prop in expected["properties"].items():
        for key in ("minimum", "maximum", "default", "description", "enum", "minLength", "maxLength"):
            assert advertised["properties"][name].get(key) == prop.get(key), (name, key)


def test_calls_every_tool_and_output_matches_schema(tiny_db):
    async def go():
        async with Client(build_server(tiny_db)) as client:
            return {name: await client.call_tool(name, args) for name, args in SAMPLE_CALLS.items()}

    results = run(go)
    for name, result in results.items():
        assert not result.is_error, (name, result.content)
        # structured_content must parse back into the tool's output model.
        TOOLS_BY_NAME[name].output_model.model_validate(result.structured_content)
    assert results["get_link"].structured_content["status"] == "down"
    assert results["get_service_path"].structured_content["elements"] == ["ONT1", "OLT1", "AGG1", "CR1"]


@pytest.mark.parametrize("name, args, message", [
    ("get_link", {"link_id": "L99"}, "No link with id 'L99'"),
    ("get_kpi_series", {"ne_id": "AGG1", "metric": "rx_power_dbm"}, "pass port_id"),
    ("list_active_alarms", {"limit": 500}, "less than or equal to 200"),
    ("get_network_element", {}, "ne_id"),
])
def test_bad_calls_return_readable_errors(tiny_db, name, args, message):
    async def go():
        async with Client(build_server(tiny_db)) as client:
            return await client.call_tool(name, args)

    result = run(go)
    assert result.is_error and message in result.content[0].text


def test_unknown_arguments_are_dropped_by_the_sdk(tiny_db):
    """Documents SDK behaviour: extra arguments are ignored, not rejected, at the MCP layer.

    The tool layer itself rejects them (``extra="forbid"``, see test_tools_alarms),
    and Day 3's guardrails validate against the input model before calling MCP.
    If the SDK starts rejecting extras, this test tells us to simplify.
    """
    async def go():
        async with Client(build_server(tiny_db)) as client:
            return await client.call_tool("list_active_alarms", {"severity": "critical"})

    result = run(go)
    assert not result.is_error and result.structured_content["total"] == 4


def test_tools_cannot_write(tiny_db):
    """No tool can change the database; every call goes through a read-only connection."""
    before = tiny_db.read_bytes()

    async def go():
        async with Client(build_server(tiny_db)) as client:
            for name, args in SAMPLE_CALLS.items():
                await client.call_tool(name, args)

    run(go)
    assert tiny_db.read_bytes() == before


def test_missing_database_fails_fast(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_server(tmp_path / "missing.db")


def test_stdio_transport_lists_and_calls_every_tool(tiny_db):
    """The real thing: launch ``python -m netops.mcp_server`` and talk to it over stdin/stdout."""
    params = StdioServerParameters(command=sys.executable, args=["-m", "netops.mcp_server", "--db", str(tiny_db)])

    async def go():
        with anyio.fail_after(60):  # never hang the suite if the subprocess stalls
            async with Client(params) as client:
                names = [t.name for t in (await client.list_tools()).tools]
                # Not search_runbooks: in a real subprocess it would load the embedding model.
                results = {name: await client.call_tool(name, args) for name, args in SAMPLE_CALLS.items()
                           if name != "search_runbooks"}
                return names, results

    names, results = run(go)
    assert set(names) == set(SAMPLE_CALLS)
    assert all(not r.is_error for r in results.values())
    assert results["find_services_on"].structured_content["total"] == 2
