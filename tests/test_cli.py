"""Tests for the netops-triage CLI, with the fake LLM and the real stdio MCP server."""

from __future__ import annotations

import io

import anyio
import pytest

from netops import cli
from netops.agent.llm import FakeChat, Message, fake_tool_call
from fakes import STAND_IN, report_msg


def test_run_streams_steps_and_returns_final_state(tiny_db):
    llm = FakeChat([fake_tool_call("get_link", link_id="L2"),
                    Message(role="assistant", text="Fibre cut on L2."), report_msg()])
    out = io.StringIO()

    async def go():
        with anyio.fail_after(60):  # over stdio: never hang the suite
            return await cli.run(tiny_db, "q", llm, 12, 60.0, guards=STAND_IN, out=out)

    state = anyio.run(go)
    printed = out.getvalue()
    assert '[plan] -> get_link({"link_id":"L2"})' in printed
    assert "[act]   get_link: ok" in printed
    assert "Fibre cut on L2." in printed
    assert state["report"].root_causes[0].entity_id == "L2"
    assert state["tool_calls_made"] == 1

    report_out = io.StringIO()
    cli.print_report(state, report_out)
    assert "Root cause: fibre_cut on link L2" in report_out.getvalue()
    assert "Impacted services: SVC1" in report_out.getvalue()


def test_main_refuses_to_run_without_guardrails(tiny_db, monkeypatch, capsys):
    monkeypatch.setattr(cli, "unimplemented_guardrails", lambda: ["budget_exhausted"])
    assert cli.main(["--db", str(tiny_db)]) == 2
    assert "guardrails.py is not finished" in capsys.readouterr().err


def test_main_needs_an_api_key(tiny_db, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "unimplemented_guardrails", lambda: [])
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # no .env here
    assert cli.main(["--db", str(tiny_db)]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().err


def test_main_rejects_a_missing_scenario(tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["--scenario", "nope", "--scenarios-dir", str(tmp_path)])


def test_load_dotenv_reads_values_without_overriding_real_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nGEMINI_API_KEY='abc'\nGEMINI_MODEL=m1\nBROKEN LINE\n", encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "from-shell")
    cli.load_dotenv(env)
    import os
    assert os.environ["GEMINI_API_KEY"] == "abc"
    assert os.environ["GEMINI_MODEL"] == "from-shell"
    monkeypatch.delenv("GEMINI_API_KEY")


def test_unimplemented_guardrails_are_detected():
    """Today all four are stubs; this list shrinks as you implement them."""
    missing = cli.unimplemented_guardrails()
    assert set(missing) <= {"budget_exhausted", "validate_tool_args", "require_approval", "find_ungrounded_ids"}


def test_the_plan_nudge_is_printed():
    from netops.agent.prompts import PLAN_NUDGE
    out = io.StringIO()
    cli.print_update("plan", {"messages": [Message(role="user", text=PLAN_NUDGE)]}, out)
    assert "asking again" in out.getvalue()
