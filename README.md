# Network Alert Triage Agent

An LLM agent that triages network faults on a simulated network management system (NMS): it reads alarms, topology, inventory and performance counters through tools, finds the root cause of a fault, lists impacted services, and proposes actions that a human must approve.

> **All network data, names and runbooks in this repository are synthetic.**

## Why I'm building this

Detection produces alerts; triaging those alerts is the next problem. This project extends CGSTATEBot's routing into routing an investigation across tools, and reuses the RTI tool's human approval step as the gate for any write action. I also set out to learn how to build, guard and evaluate LLM agents properly.

_(Draft: rewrite in your own words.)_

Status: **Day 4**. The agent triages a scenario end to end from the command line: it reads the network through tools, looks up a runbook, reports, and asks before it writes anything. Five of the seven fault types are still stubs, and there are no evaluation numbers yet. See `docs/PLAN.md` for the plan and `DECISIONS.md` for design choices.

## Architecture

```mermaid
flowchart TB
    you([You]) -->|netops-triage| plan
    subgraph agent [Agent: LangGraph state machine]
        plan --> act --> reflect
        reflect -->|needs more evidence| act
        reflect --> report --> approval
        approval -->|approved| execute
    end
    approval <-->|"y / N for each action"| you
    act -->|MCP over stdio| reads[Read server<br/>9 tools]
    execute -->|MCP over stdio| writes[Write server<br/>2 tools]
    reads -->|read-only connection| db[(NMS database<br/>SQLite)]
    reads --> rb[(Runbooks<br/>Qdrant)]
    writes --> db
    sim[Simulator] --> db
    sim --> truth[/Ground truth JSON<br/>never shown to the agent/]
```

- **Simulator** (`sim/`): builds a 40-80 element network from a seed, breaks something, and writes what the NMS would see. The right answer goes to a separate file.
- **Tools** (`tools/`, `mcp_server.py`): plain functions over SQLite with Pydantic inputs and outputs, served over MCP.
- **Agent** (`agent/`): an explicit graph, so every step is a function that can be tested with a scripted model. Guardrails check every tool call: step budget, argument validation, approval, and whether the report's IDs really appeared in a tool result.
- **Runbooks** (`rag/`, `data/runbooks/`): 15 short documents, one chunk per heading, searched by meaning.

### How a write is kept behind a human

1. The model is never offered the write tools. Code, not the model, turns the finished report into proposed actions.
2. A write the model tries anyway is refused by a guardrail, and the server it talks to does not have that tool.
3. The graph pauses. You see each action with all its arguments, and anything but `y` is a no.
4. Only then does the agent start the write server, and run exactly what you approved. Your name is stored with every write.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev,rag]"       # rag: the embedding model for runbook search (brings in PyTorch)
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

Add `--noise light` or `--noise heavy` for unrelated background alarms.

## MCP server

The read tools (alarms, inventory, topology, services, KPIs, runbook search) are served over MCP (stdio) against one scenario database:

```bash
netops-mcp --db data/scenarios/s0007-fibre_cut.db
```

Every one of them uses a read-only database connection. The two write tools (`create_incident_ticket`, `acknowledge_alarms`) are only there when the server is started with `--writes`, and then it has nothing else. The agent does that after you approve something. If you connect another MCP client with `--writes`, the approval step is not in between.

## Runbook search

```bash
netops-runbooks search "link keeps going up and down"
```

The first search downloads the embedding model (about 90 MB). The index is built in memory; to keep it on a Qdrant server instead, set `QDRANT_URL` and run `netops-runbooks ingest`. Without the `rag` extra the agent still works, and leaves the runbook steps out.

## Triage agent

The agent is a LangGraph state machine: **plan** (read the question, choose first tools) → **act** (run tool calls over MCP, each checked by the guardrails) → **reflect** (enough evidence? else back to act, within a step budget) → **report** (a validated `TriageReport`) → **approval** (you decide) → **execute** (what you approved). The CLI launches the MCP server for one scenario and streams each step:

```bash
cp .env.example .env               # then put your GEMINI_API_KEY in .env
netops-sim --seed 11 --fault fibre_cut
netops-triage --scenario s0011-fibre_cut --show-truth
```

`--read-only` stops after the report. Without a terminal to ask at, nothing is approved.

`--show-truth` prints the ground truth after the run, for comparison; the agent never sees it. The agent refuses to start until `agent/guardrails.py` is implemented.

## Limitations

- All data is synthetic, and the fault models are simplified: no protection switching, one fault at a time, a snapshot instead of a live network.
- The approval name is whatever the CLI is given; there is no login.
- One LLM provider (Gemini).
- No evaluation yet, so no claim about accuracy.

## Development note

I built this project with Claude Code as an assistant: it wrote the scaffolding (packaging, schema, data plumbing, tests for its own code), explained it, and reviewed my code. I wrote the core logic myself: the rule-based baseline, the evaluation metrics, the guardrails, and the fault cascades from Day 4 on. The first two fault cascades (fibre cut, node power failure) were written by Claude Code on Day 1, before this split was agreed; I reviewed them line by line and own them. Design decisions are logged in `DECISIONS.md`, and the commit history is kept in small steps.
