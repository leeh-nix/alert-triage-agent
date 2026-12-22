"""Tests for the netops-triage CLI, with the fake LLM and the real stdio MCP server."""

from __future__ import annotations

import io

import anyio
import pytest

from netops import cli
from netops.agent.llm import FakeChat, Message, Usage, fake_tool_call
from netops.db.store import connect_readonly
from fakes import GOOD_REPORT, STAND_IN, report_msg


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


# --- Approval prompt -------------------------------------------------------------------------


def run_cli(db, answers, **kwargs):
    """One run over real stdio servers. ``answers`` are typed at the prompts in order; None = no terminal."""
    llm = FakeChat([fake_tool_call("list_active_alarms"), fake_tool_call("find_services_on", entity_id="L2"),
                    Message(role="assistant", text="done"), report_msg()])
    out = io.StringIO()
    typed = iter(answers or [])
    ask = (lambda prompt: next(typed)) if answers else None

    async def go():
        with anyio.fail_after(60):
            return await cli.run(db, "q", llm, 12, 60.0, guards=STAND_IN, out=out, ask=ask,
                                 approver="dana", **kwargs)

    return anyio.run(go), out.getvalue()


def tickets_and_acks(db):
    conn = connect_readonly(db)
    try:
        return ([tuple(r) for r in conn.execute("SELECT root_cause_entity, approved_by FROM tickets")],
                conn.execute("SELECT COUNT(*) FROM alarm_acks").fetchone()[0])
    finally:
        conn.close()


def test_the_report_is_shown_before_the_question_and_yes_writes(tiny_db):
    _, printed = run_cli(tiny_db, ["y", "yes"])
    assert printed.index("=== Triage report ===") < printed.index("=== Approval needed")
    assert "root_cause_entity: L2" in printed                 # the arguments, in full
    assert "create_incident_ticket: ok" in printed and "TCK000001" in printed
    assert tickets_and_acks(tiny_db) == ([("L2", "dana")], 3)


def test_each_action_is_asked_about_separately(tiny_db):
    _, printed = run_cli(tiny_db, ["n", "y"])
    assert tickets_and_acks(tiny_db) == ([], 3)


@pytest.mark.parametrize("answer", ["", "n", "maybe", "yess"])
def test_anything_else_is_a_no(tiny_db, answer):
    _, printed = run_cli(tiny_db, [answer, answer])
    assert tickets_and_acks(tiny_db) == ([], 0)
    assert "Nothing was changed" in printed


def test_without_a_terminal_nothing_is_approved(tiny_db):
    _, printed = run_cli(tiny_db, None)
    assert tickets_and_acks(tiny_db) == ([], 0)
    assert "no terminal" in printed and "Nothing was changed" in printed


def test_read_only_run_never_asks(tiny_db):
    state, printed = run_cli(tiny_db, None, writes=False)
    assert "Approval" not in printed and state["proposed_writes"] == []


def test_text_from_the_model_cannot_redraw_the_prompt():
    """Escape codes could hide or fake a line of what the human approves."""
    shown = cli.printable("fibre cut\x1b[2K\rnothing to see\nsecond line")
    assert "\x1b" not in shown and "\r" not in shown and "\n" in shown


def test_no_escape_code_reaches_the_terminal_from_a_report(tiny_db):
    nasty = GOOD_REPORT.model_copy(update={"evidence": ["ok \x1b[8m hidden"], "runbook_steps": ["\x1b[2J step"]})
    out = io.StringIO()
    cli.print_report({"report": nasty, "usage": Usage(), "tool_calls_made": 0}, out)
    cli.print_update("plan", {"messages": [Message(role="assistant", text="\x1b[8mplan")]}, out)
    assert "\x1b" not in out.getvalue() and "step" in out.getvalue()


def test_the_api_key_is_not_passed_to_the_nms_server(tiny_db, monkeypatch):
    from netops.agent.nms_client import stdio_params
    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setenv("QDRANT_URL", "http://localhost:6333")
    env = stdio_params(tiny_db).env
    assert env["QDRANT_URL"] == "http://localhost:6333" and "GEMINI_API_KEY" not in env
