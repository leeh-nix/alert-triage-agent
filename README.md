# Network Alert Triage Agent

An LLM agent that triages network faults on a simulated network management system (NMS): it reads alarms, topology, inventory and performance counters through tools, finds the root cause of a fault, lists impacted services, and proposes actions that a human must approve.

> **All network data, names and runbooks in this repository are synthetic.**

## Why I'm building this

Detection produces alerts; triaging those alerts is the next problem. This project extends CGSTATEBot's routing into routing an investigation across tools, and reuses the RTI tool's human approval step as the gate for any write action. I also set out to learn how to build, guard and evaluate LLM agents properly.

_(Draft: rewrite in your own words.)_

Status: **Day 3** — simulator foundation (schema, topology generator, two fault types with ground truth), nine read tools served over MCP, and a LangGraph agent (plan → act → reflect → report) on Gemini with a CLI. See `docs/PLAN.md` for the full plan and `DECISIONS.md` for design choices.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest

# Generate a scenario and print its alarms
netops-sim --seed 7 --fault fibre_cut --show-alarms
# -> data/scenarios/s0007-fibre_cut.db   (what the agent will query)
#    data/scenarios/s0007-fibre_cut.json (ground truth, evaluator only)
```

Inspect the database with any SQLite browser, or:

```bash
sqlite3 data/scenarios/s0007-fibre_cut.db "SELECT * FROM alarms ORDER BY raised_at;"
```

## MCP server

The read tools (alarms, inventory, topology, services, KPIs, runbook search stub) are served over MCP (stdio) against one scenario database:

```bash
netops-mcp --db data/scenarios/s0007-fibre_cut.db
```

Every tool uses a read-only database connection. Write tools (tickets, acknowledgements) come later, behind a human approval gate.

## Triage agent

The agent is a LangGraph state machine: **plan** (read the question, choose first tools) → **act** (run tool calls over MCP, each checked by the guardrails) → **reflect** (enough evidence? else back to act, within a step budget) → **report** (a validated `TriageReport`). The CLI launches the MCP server for one scenario and streams each step:

```bash
cp .env.example .env               # then put your GEMINI_API_KEY in .env
netops-sim --seed 11 --fault fibre_cut
netops-triage --scenario s0011-fibre_cut --show-truth
```

`--show-truth` prints the ground truth after the run, for comparison; the agent never sees it. The agent refuses to start until `agent/guardrails.py` is implemented.

## Development note

I built this project with Claude Code as an assistant: it wrote the scaffolding (packaging, schema, data plumbing, tests for its own code), explained it, and reviewed my code. I wrote the core logic myself: the rule-based baseline, the evaluation metrics, the guardrails, and the fault cascades from Day 4 on. The first two fault cascades (fibre cut, node power failure) were written by Claude Code on Day 1, before this split was agreed; I reviewed them line by line and own them. Design decisions are logged in `DECISIONS.md`, and the commit history is kept in small steps.
