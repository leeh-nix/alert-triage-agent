"""``netops-triage``: run the triage agent on one scenario from the terminal.

    netops-triage --scenario s0011-fibre_cut           # looks in data/scenarios/
    netops-triage --db path/to/scenario.db --question "Why is SVC006 down?"
    netops-triage --scenario s0011-fibre_cut --show-truth   # print ground truth after the run

What happens:

1. Load ``GEMINI_API_KEY`` (and optional ``GEMINI_MODEL``) from ``.env``.
2. Launch the MCP server for the scenario database as a subprocess (stdio).
3. Stream the graph: each node's output is printed as it finishes, so you
   watch the agent plan, call tools and reflect.
4. Print the ``TriageReport`` and any IDs the groundedness check flagged.
5. If the report leads to write actions (a ticket, acknowledgements), show each
   one in full and ask ``[y/N]``. Only what you approve is run. ``--read-only``
   skips this step.

``--show-truth`` reads ``<scenario>.json`` only *after* the run, for a human to
compare; the agent never sees it.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import textwrap
from collections.abc import Callable
from functools import partial
from pathlib import Path

import anyio
from langgraph.types import Command

from netops.agent import guardrails
from netops.agent.answer import TriageReport
from netops.agent.graph import (DEFAULT_MAX_TOOL_CALLS, DEFAULT_TIMEOUT_S, AgentContext, Guardrails,
                                build_graph, initial_state, make_checkpointer)
from netops.agent.llm import ChatModel, GeminiChat
from netops.agent.nms_client import connect_nms
from netops.agent.prompts import DEFAULT_QUESTION, PLAN_NUDGE
from netops.sim.scenarios import DEFAULT_OUT_DIR


def load_dotenv(path: str | Path = ".env") -> None:
    """Minimal ``.env`` reader: ``KEY=value`` lines; real environment variables win.

    Ten lines instead of the python-dotenv dependency, which is not in PLAN §4.
    """
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def unimplemented_guardrails() -> list[str]:
    """Names of guardrail functions that still raise NotImplementedError."""
    probes = {
        "budget_exhausted": lambda: guardrails.budget_exhausted(0, 0.0, max_tool_calls=1, timeout_s=1.0),
        "validate_tool_args": lambda: guardrails.validate_tool_args("get_link", {"link_id": "L1"}),
        "require_approval": lambda: guardrails.require_approval("get_link", []),
        "find_ungrounded_ids": lambda: guardrails.find_ungrounded_ids(
            TriageReport(root_causes=[], root_alarm_ids=[], symptom_alarm_ids=[], impacted_services=[],
                         evidence=[], needs_human=True), []),
    }
    missing = []
    for name, probe in probes.items():
        try:
            probe()
        except NotImplementedError:
            missing.append(name)
        except Exception:  # implemented, just unhappy with the probe's arguments
            pass
    return missing


# --- Printing -------------------------------------------------------------------------------


def _short(text: str, width: int = 160) -> str:
    text = printable(" ".join(text.split()))
    return text if len(text) <= width else text[: width - 3] + "..."


def printable(text: str) -> str:
    """``text`` without control characters, except newlines.

    Model and alarm text ends up in the approval prompt. A terminal escape code
    in it could erase or overwrite a line, so that what you see is not what you
    approve.
    """
    return "".join(ch if ch.isprintable() or ch == "\n" else "?" for ch in text)


def print_update(node: str, update: dict, out=sys.stdout) -> None:
    """Print what one node just did."""
    for m in update.get("messages", []):
        if m.role == "user" and m.text == PLAN_NUDGE:
            out.write(f"[{node}] no tool call in the plan: asking again, tool call required\n")
        if m.role == "assistant":
            if m.text and node != "report":
                out.write(f"\n[{node}] {textwrap.indent(printable(m.text.strip()), '  ').strip()}\n")
            for c in m.tool_calls:
                out.write(f"[{node}] -> {c.name}({json.dumps(c.args, separators=(',', ':'))})\n")
    for e in update.get("tool_log", []):
        out.write(f"[act]   {e.name}: {e.status}, {e.latency_ms:.0f} ms: {_short(e.output)}\n")
    if update.get("stop_reason"):
        out.write(f"\n[reflect] stopping: {update['stop_reason']}\n")
    for e in update.get("write_log", []):
        out.write(f"[execute] {e.name}: {e.status}: {_short(e.output)}\n")


def print_report(state: dict, out=sys.stdout) -> None:
    report: TriageReport = state["report"]

    def write(text: str) -> None:
        out.write(printable(text))

    write("\n=== Triage report ===\n")
    for rc in report.root_causes:
        write(f"Root cause: {rc.fault_type} on {rc.entity_type} {rc.entity_id} "
                  f"(confidence {rc.confidence:.2f})\n")
    if not report.root_causes:
        write("Root cause: none found\n")
    write(f"Root alarms:       {', '.join(report.root_alarm_ids) or '-'}\n")
    write(f"Symptom alarms:    {', '.join(report.symptom_alarm_ids) or '-'}\n")
    write(f"Impacted services: {', '.join(report.impacted_services) or '-'}\n")
    write("Evidence:\n" + "".join(f"  - {e}\n" for e in report.evidence))
    if report.runbook_steps:
        write("Runbook steps:\n" + "".join(f"  - {r}\n" for r in report.runbook_steps))
    if report.proposed_actions:
        write("Suggested next steps:\n" + "".join(f"  - {a}\n" for a in report.proposed_actions))
    write(f"Needs human: {'yes' if report.needs_human else 'no'}\n")
    if not state.get("report_valid", True):
        write("Warning: the model's report failed validation; this is a placeholder.\n")
    if state.get("ungrounded_ids"):
        write(f"Warning: IDs not seen in any tool output: {', '.join(state['ungrounded_ids'])}\n")
    usage = state["usage"]
    write(f"\n{state['tool_calls_made']} tool calls, {usage.input_tokens} input / "
              f"{usage.output_tokens} output tokens\n")


# --- Approval -------------------------------------------------------------------------------


def ask_approval(actions: list[dict], approver: str, ask: Callable[[str], str] | None, out=sys.stdout) -> dict:
    """Show every proposed write in full, ask about each, and return the answer for the graph.

    ``ask`` is ``input`` in a real terminal. It is None when there is no
    terminal to ask at (a script, a CI job); then nothing is approved.
    """
    out.write("\n=== Approval needed: nothing has been changed yet ===\n")
    approved = []
    for i, action in enumerate(actions):
        out.write(f"\nAction {i + 1} of {len(actions)}: {action['tool']}\n")
        for name, value in action["args"].items():
            shown = printable(", ".join(value) if isinstance(value, list) else str(value))
            out.write(f"  {name}: {shown.replace(chr(10), chr(10) + '    ')}\n")
        if ask is None:
            continue
        out.flush()
        try:
            answer = ask(f"Approve as {approver}? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() in ("y", "yes"):
            approved.append(i)
    if ask is None:
        out.write("\nNot approved: there is no terminal to ask at.\n")
    if not approved:
        out.write("\nNothing was changed.\n")
    return {"approved": approved, "approved_by": approver}


# --- Running ---------------------------------------------------------------------------------


async def run(db: Path, question: str, llm: ChatModel, max_tool_calls: int, timeout_s: float,
              guards: Guardrails | None = None, out=sys.stdout, writes: bool = True,
              ask: Callable[[str], str] | None = None, approver: str = "operator") -> dict:
    graph = build_graph(make_checkpointer())
    # The checkpointer files a paused run under this ID; there is only one run per process.
    config = {"configurable": {"thread_id": "cli"}}
    final: dict = {}
    async with connect_nms(db) as tools:
        ctx = AgentContext(llm=llm, tools=tools, guardrails=guards or Guardrails(),
                           max_tool_calls=max_tool_calls, timeout_s=timeout_s,
                           connect_writer=(lambda: connect_nms(db, writes=True)) if writes else None)
        # Two stream modes at once: "updates" yields {node: what it returned}
        # after each node (for printing), "values" yields the whole state.
        async def stream(graph_input) -> list[dict] | None:
            """Run until the end or the next pause; returns the actions to approve, if paused."""
            nonlocal final
            actions = None
            async for mode, chunk in graph.astream(graph_input, config, context=ctx,
                                                   stream_mode=["updates", "values"]):
                if mode == "values":
                    final = chunk
                elif "__interrupt__" in chunk:
                    actions = chunk["__interrupt__"][0].value["actions"]
                else:
                    for node, update in chunk.items():
                        print_update(node, update, out)
            return actions

        actions = await stream(initial_state(question))
        print_report(final, out)
        if actions:
            await stream(Command(resume=ask_approval(actions, approver, ask, out)))
    return final


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Triage the alarms in one scenario with the LLM agent.")
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--scenario", help=f"scenario ID, e.g. s0011-fibre_cut (in {DEFAULT_OUT_DIR}/)")
    where.add_argument("--db", type=Path, help="path to a scenario database")
    parser.add_argument("--scenarios-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--question", default=DEFAULT_QUESTION)
    parser.add_argument("--model", help="Gemini model (default: $GEMINI_MODEL or the built-in default)")
    parser.add_argument("--max-tool-calls", type=int, default=DEFAULT_MAX_TOOL_CALLS)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="seconds")
    parser.add_argument("--show-truth", action="store_true",
                        help="after the run, print the scenario's ground truth for comparison")
    parser.add_argument("--json", type=Path, help="also write the report as JSON to this file")
    parser.add_argument("--read-only", action="store_true", help="only report; propose no write actions")
    parser.add_argument("--approver", default=getpass.getuser(),
                        help="name recorded on approved writes (default: your login name)")
    args = parser.parse_args(argv)

    db = args.db or args.scenarios_dir / f"{args.scenario}.db"
    if not db.exists():
        parser.error(f"no scenario database at {db} (generate one with netops-sim)")

    missing = unimplemented_guardrails()
    if missing:
        print(f"agent/guardrails.py is not finished: {', '.join(missing)} still raise "
              "NotImplementedError. The agent does not run without its guardrails.", file=sys.stderr)
        return 2

    load_dotenv()
    try:
        llm = GeminiChat(model=args.model)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2

    print(f"Triage of {db.name} with {llm.name}, at most {args.max_tool_calls} tool calls")
    ask = input if sys.stdin.isatty() else None
    state = anyio.run(partial(run, writes=not args.read_only, ask=ask, approver=args.approver),
                      db, args.question, llm, args.max_tool_calls, args.timeout)

    if args.json:
        args.json.write_text(state["report"].model_dump_json(indent=2) + "\n", encoding="utf-8")
    if args.show_truth:
        truth = db.with_suffix(".json")
        print("\n=== Ground truth (not shown to the agent) ===")
        print(truth.read_text(encoding="utf-8") if truth.exists() else f"(no {truth.name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
