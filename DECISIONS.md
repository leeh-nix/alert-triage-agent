# Decisions

One entry per significant decision: what, what else was considered, and why.
Section numbers (§) refer to `docs/PLAN.md`.

---

## 2026-12-21 — Day 1 needs only Pydantic and pytest
**Decision:** Day 1 depends on `pydantic` (runtime) and `pytest` (dev). Graph logic (adjacency, BFS shortest path, reachability) is written by hand in `sim/topology.py`.
**Alternatives:** `networkx` for graph algorithms.
**Why:** networkx is not in §4, and the network is ~60 nodes, so a 20-line BFS is enough and is easy to explain line by line. Revisit if we need k-shortest paths or protection routing.

## 2026-12-21 — `src/` layout, installable package with a `netops-sim` script
**Decision:** Code lives in `src/netops`, installed with `pip install -e .[dev]`.
**Alternatives:** flat layout, running modules by path.
**Why:** the `src/` layout stops tests from accidentally importing the working directory instead of the installed package, and the console script gives reviewers one command to try.

## 2026-12-21 — One SQLite file per scenario
**Decision:** each scenario writes its own `data/scenarios/<id>.db`, next to `<id>.json` (ground truth).
**Alternatives:** one shared database with a `scenario_id` column on every table.
**Why:** isolation. The agent can only ever see one scenario, cannot leak data across scenarios through a careless query, and the schema stays exactly as in §5. The cost (many small files) is negligible. `.db` files are git-ignored because they are reproducible from the seed.

## 2026-12-21 — Read-only connections enforced by SQLite, twice
**Decision:** `connect_readonly` opens the file with the `mode=ro` URI flag *and* sets `PRAGMA query_only`.
**Alternatives:** trusting read tools to only issue `SELECT`s.
**Why:** defence in depth for the prompt-injection story: even if a read tool were tricked into running a write, the database engine refuses it. A test proves the INSERT fails.

## 2026-12-21 — Schema CHECK constraints on enumerations
**Decision:** columns like `severity`, `event_type`, `ne_type`, `metric` have `CHECK (... IN (...))`.
**Alternatives:** free text validated only in Python.
**Why:** the simulator cannot silently write a typo ("critcal") that would later confuse the agent or the evaluator. Cheap and self-documenting.

## 2026-12-21 — Dataclasses inside the simulator, Pydantic at boundaries
**Decision:** topology objects and fault effects are frozen dataclasses; the ground-truth file is a Pydantic model (`ScenarioTruth`).
**Alternatives:** Pydantic everywhere.
**Why:** validation earns its keep where data crosses a boundary (a file written by one program and read by another, later tool inputs/outputs). Inside one module, dataclasses are lighter and just as clear.

## 2026-12-21 — Determinism: one `random.Random(seed)` per generator, fixed base time
**Decision:** never use the global `random` module; `build_topology` makes its own `Random(seed)`, the scenario makes another for fault and KPIs. Timestamps start from a fixed base time.
**Why:** same seed gives a byte-identical database (tested with `iterdump`). The topology's RNG is separate so that changing fault or KPI code never changes which network a seed produces.

## 2026-12-21 — Topology shape and size
**Decision:** 3-4 core routers in a ring; 2 rings of 5-6 or 3 rings of 3-4 aggregation nodes, each ring dual-homed between two adjacent core routers; 1-2 gNodeBs per aggregation node (60% microwave, 40% fibre uplink) and a 70% chance of an OLT with 2-3 ONTs. Gives 36-78 elements (mean ~57 over 1,000 seeds).
**Alternatives:** independently random ring count and ring length (gave 28-91, outside §6's 40-80 target too often).
**Why:** tying ring length to ring count keeps the size in range while still varying shape. A few seeds fall slightly under 40; acceptable for "about 40-80".

## 2026-12-21 — Services follow one shortest path; no protection switching
**Decision:** each service runs from an ONT or gNodeB to the nearest core router along a BFS shortest path (ties broken by sorted IDs). A fault on any link or element of that path takes the service down, even if the ring offers another route.
**Alternatives:** model 1+1 protection or rerouting.
**Why:** keeps the ground truth unambiguous ("services on the cut link are down") for the MVP. Real rings often have protection; this is listed as a limitation and is a good "what next" topic.

## 2026-12-21 — Management reachability is routed, separately from services
**Decision:** an element is `unreachable` only when no path to any core router remains (the NMS polls over any route). Unreachable and powered-off elements stop producing KPIs.
**Why:** this is how a management network (DCN) behaves, and it makes "missing KPIs" a piece of evidence the agent can use.

## 2026-12-21 — Alarms from isolated elements are not delivered (refines §6)
**Decision:** an alarm raised on an element the NMS can no longer reach is dropped. Exceptions: the power-failure "dying gasp" (sent in the element's last milliseconds) and `ne_unreachable` alarms, which the NMS raises itself.
**Alternatives:** §6 literally says "LOS on both ports" for a fibre cut.
**Why:** realism. If the cut fibre was an access element's only uplink, the far end's LOS cannot reach the NMS. So a fibre cut may show one LOS instead of two, and the agent must reason from topology and the unreachable alarms. The ground truth lists only alarms actually in the database.

## 2026-12-21 — Who raises which alarm
**Decision:**
- Fibre cut: root = `loss_of_signal` (critical, communications) on each reachable end port.
- Power failure: root = `power_problem` (critical, equipment) on the element; symptoms = `loss_of_signal` on each neighbour's facing port.
- Both: `ne_unreachable` (major) on each isolated/dead element after 30-90 s; `service_unavailable` (major) on the service's head-end core router after 5-60 s, one per impacted service.
**Why:** mirrors X.733 event types, and gives a realistic order of arrival (root first, symptoms trailing). Core routers and ONTs are excluded as power-failure targets on Day 1: core routers are the service head-ends, and a single ONT going dark is trivial.

## 2026-12-21 — Fault targets weighted by services carried
**Decision:** a fault target is chosen with probability proportional to the number of services it carries; targets carrying none are never chosen.
**Alternatives:** uniform choice.
**Why:** most links are single-customer access drops, so a uniform pick mostly produced 1-service cascades. Weighting gives more interesting scenarios while still including small ones.

## 2026-12-21 — Alarm IDs assigned in arrival order
**Decision:** `ALM000001…` in order of `raised_at`.
**Why:** like a real NMS sequence number. The ID itself carries no hint of root vs symptom; arrival order does, which is legitimate evidence an engineer would use too.

## 2026-12-21 — Ground truth has extra fields
**Decision:** besides §6's fields, `<id>.json` records `root_alarm_ids`, `symptom_alarm_ids`, `fault_start`, `window_start`, `window_end`.
**Why:** lets the evaluator score root-vs-symptom classification (the `TriageReport` has those fields) and tells the agent harness which time window to ask about.

## 2026-12-21 — Project renamed to Network Alert Triage Agent
**Decision:** the project is now "Network Alert Triage Agent" (distribution name `network-alert-triage-agent`). The Python import package stays `netops` and the CLI stays `netops-sim`.
**Alternatives:** renaming the import package too.
**Why:** the new name says what the project does. `netops` is a generic word for network operations, so the import name can stay, which avoids churn in every import and test.

## 2026-12-21 — Who writes what
**Decision:** I write the fault cascades, rule baseline, evaluation metrics and guardrails. Claude Code writes the scaffolding, explains key lines, summarises each session, and commits in small steps. For my parts, Claude Code may write stubs, signatures and contract tests but not the implementation.
**Why:** these four parts are the core of the project; I want to have written them, not just read them. The README says so openly.

## 2026-12-21 — Keep the Day 1 fault cascades written by Claude Code
**Decision:** `sim/faults.py` (fibre cut, node power failure) stays as Claude Code wrote it on Day 1. I review it line by line and own it; the README says so. Fault types added on Day 4 are mine.
**Alternatives:** stub it and rewrite it myself against the existing tests; stub it and keep Claude's version on a side branch.
**Why:** saves a day on the way to the MVP, the code is covered by 42 tests, and the shared `_consequences`/`_raise` structure gives me a pattern to follow for the remaining fault types. Being honest about it in the README matters more than having typed it.

## 2026-12-21 — Use the MCP Python SDK 2.x (`MCPServer`), pinned `<3`
**Decision:** write the server against `mcp` 2.3 (`mcp.server.mcpserver.MCPServer`), pinned `mcp>=2.3,<3`.
**Alternatives:** pin `mcp<2` and use `FastMCP`, which most tutorials show.
**Why:** 2.x is current and installed; in 2.x `FastMCP` was renamed `MCPServer` and other APIs changed, so v1 examples don't run. Pinning the major version stops a future 3.0 breaking the server silently. `langchain-mcp-adapters` (Day 3) talks to the server over stdio, so it does not care which SDK the server uses.

## 2026-12-21 — Tools are plain functions; MCP is a thin wrapper
**Decision:** each tool is `tool(conn, InputModel) -> OutputModel` in `netops/tools/`, listed once in `tools/registry.py`. `mcp_server.py` wraps every entry; it holds no query logic.
**Alternatives:** write the SQL directly inside `@server.tool()` functions.
**Why:** the tools can be unit tested without MCP, the evaluator and baselines can call them directly, and swapping the transport (or SDK version) touches one file.

## 2026-12-21 — MCP input schemas generated from the Pydantic input models
**Decision:** `_signature_from_model` builds each MCP handler's signature from its input model's fields, so bounds and descriptions are written once in `tools/schemas.py`. A test checks the advertised schema matches the model.
**Alternatives:** hand-write a matching signature per tool (constraints in two places, can drift); take one `params: InputModel` argument (the LLM sees a nested `{"params": {...}}` object, which models fill in less reliably).
**Why:** one source of truth with flat arguments. Known gap: the SDK drops unknown arguments instead of rejecting them. The tool layer's input models use `extra="forbid"`, and Day 3's guardrails validate against them before calling MCP; a test documents the SDK behaviour.

## 2026-12-21 — A fresh read-only connection per tool call
**Decision:** every MCP call opens `connect_readonly(db)` and closes it afterwards.
**Alternatives:** one shared connection for the server's lifetime.
**Why:** the SDK runs sync tools in worker threads, and a `sqlite3` connection must not be shared across threads. Opening SQLite is microseconds next to an LLM round trip. Read-only at the engine level means even a bug in a read tool cannot change data.

## 2026-12-21 — The NMS clock is the newest sample in the database
**Decision:** "now" for every relative window (`window_minutes`, `minutes_since_last_sample`) is the latest KPI timestamp (or latest alarm if there are no KPIs). `list_active_alarms` returns it as `nms_time`.
**Alternatives:** wall-clock time; storing "now" in a new table.
**Why:** a scenario is a snapshot from January 2026, so wall-clock time would put every alarm months in the past. The KPI poller runs to the end of the scenario, so this equals the scenario's `window_end` (tested), with no schema change.

## 2026-12-21 — Tool output conventions
**Decision:** lists are capped (default 50-100, max 200); a capped list says so with `total` plus `truncated` or `next_offset`. Alarms are returned oldest first. Unknown IDs and impossible requests raise `ToolInputError`, which reaches the model as an `is_error` result with a readable message (for example, "rx_power_dbm is reported per port on AGG1; pass port_id, one of: ..."). An empty KPI window is not an error: an element that stopped reporting is evidence.
**Why:** compact, predictable outputs keep token cost down, and the agent must know when it saw only part of a list. Oldest first because the first alarm of a burst is often the root. A readable error lets the model correct itself in one step instead of guessing.

## 2026-12-21 — `get_service_path` orients hops along the service
**Decision:** each hop is reported as `from_ne_id -> to_ne_id` in the service's direction (access end first), worked out by walking the path, plus an `elements` list.
**Why:** a link's `a`/`b` ends are arbitrary, so the raw link rows don't say which way the service runs; the agent needs "upstream of this element" to reason about root vs symptom.

## 2026-12-21 — `search_runbooks` is a stub until Day 4
**Decision:** the tool is registered now and returns no results plus a note saying runbook search is not available.
**Why:** keeps the tool list (and so the Day 3 prompt) stable, and the stub never invents runbook text.

## 2026-12-21 — Drop `langchain-mcp-adapters`; call MCP with the SDK's own `mcp.Client`
**Decision:** the agent talks to the MCP server through a 50-line wrapper over `mcp.Client` (`agent/nms_client.py`), not `langchain-mcp-adapters`.
**Alternatives:** use the adapter and downgrade to `mcp<2` (rewriting the Day 2 server against `FastMCP`); wait for an adapter release that supports 2.x.
**Why:** every released adapter (0.3.2 is the latest) requires `mcp<2` and imports `mcp.server.fastmcp`, which 2.x removed, so it cannot be installed next to our server. The graph does not need LangChain tool objects anyway: it validates arguments with our own input models and calls one method. One dependency fewer, and the MCP client code is ours to explain. Still MCP end to end: the CLI launches the server as a subprocess over stdio. Revisit if an adapter for 2.x ships.

## 2026-12-21 — Our own message types and LLM wrapper instead of LangChain chat models
**Decision:** `agent/llm.py` defines `Message`, `ToolCall`, `ToolDecl` and a `ChatModel` protocol with one async `generate` method; `GeminiChat` implements it over `google-genai`, `FakeChat` replays a script for tests.
**Alternatives:** `langchain-google-genai` chat model with LangChain messages (another dependency not in §4); calling `google-genai` directly from the graph nodes.
**Why:** the graph needs four fields per message, and owning them keeps the state easy to print and log. The wrapper keeps the provider swappable (Ollama later is one more class) and lets every graph test run offline. The cost is writing the Gemini conversion ourselves, including echoing Gemini 3's `thought_signature`s back, which the API requires in function-calling conversations.

## 2026-12-21 — Explicit plan → act → reflect → report graph, not a prebuilt ReAct agent
**Decision:** four named LangGraph nodes with conditional edges; `reflect` checks the budget and lets the model either call more tools or stop.
**Alternatives:** LangGraph's prebuilt `create_react_agent`.
**Why:** each node is a function we can test with a scripted model, the guardrails and the step budget sit at fixed, visible places, and the diagram in §8 maps one-to-one to the code. Day 4 adds `approval` and `execute` nodes after `report`.

## 2026-12-21 — Run dependencies in LangGraph's context, not in the state
**Decision:** the LLM, the MCP client, the guardrails and the budget are an `AgentContext` passed with `context=`; the state holds only data (messages, tool log, counters, report).
**Why:** the state stays serialisable, so Day 4's interrupt-based approval can checkpoint it, and tests swap the LLM or the guardrails without touching the graph.

## 2026-12-21 — A refused or failed tool call is answered, not raised
**Decision:** a guardrail refusal, a tool error or a call beyond the budget becomes a `tool` message explaining why; the model sees it on the next turn. Refused calls do not use the budget.
**Alternatives:** abort the run on the first bad call.
**Why:** models often fix a wrong argument when told what was wrong, and Gemini requires an answer to every function call. The tool log records `ok` / `tool_error` / `refused` for metrics.

## 2026-12-21 — The report is a separate JSON-mode call, retried once
**Decision:** `report` calls the model with no tools and `TriageReport`'s JSON Schema as the response schema, validates with Pydantic, retries once with the validation errors, then falls back to an empty report with `needs_human=True`.
**Why:** Gemini does not combine function calling and JSON mode reliably in one request, and the schema check must happen in our code anyway (providers do not always comply). When the budget ran out, `needs_human` is forced to true whatever the model said.

## 2026-12-21 — Graph tests use stand-in guardrails; the CLI refuses to run without the real ones
**Decision:** `agent/guardrails.py` holds signatures, docstrings and contract tests only; graph tests inject minimal stand-ins through `Guardrails(...)`. The CLI checks for `NotImplementedError` and exits with a message until all four are written.
**Why:** the guardrails are mine to write (CLAUDE.md), yet the graph's wiring still needs tests today. The contract tests skip while a function is a stub and run as soon as it is implemented, so the suite stays green and the contract is fixed.

## 2026-12-21 — Default model `gemini-3.8-flash`, overridable
**Decision:** `GEMINI_MODEL` (or `--model`) picks the model; the default is `gemini-3.8-flash`, the current stable Flash model on Google's models page; temperature 0; the SDK retries 429/5xx with backoff.
**Why:** Flash is cheap and fast enough for tool calling, and model names change often, so it must be a setting, not code.

## 2026-12-22 — No triage without evidence: nudge after a tool-less plan, and distrust weak reports
**Decision:** if `plan` returns no tool calls, the graph asks once more with Gemini's function-calling mode ANY (`require_tool_call=True`), which forces a tool call. In `report`, `needs_human` is forced to true when the budget ran out, when no tool call succeeded, or when the groundedness check finds IDs no tool returned.
**Alternatives:** always use mode ANY in `plan` (loses the written plan, which is useful in the transcript); treat a tool-less plan as an error and stop.
**Why:** the first live run (gemini-3.5-flash-lite, 5 scenarios) got 3 right; both misses wrote a plan, called no tools, and went straight to `report`. One then invented a full incident (8 made-up IDs, confidence 1.00) with `needs_human: false`. The groundedness check caught every invented ID, but only as a warning. A report the run cannot back up must never go out as confident.

## 2026-12-22 — Reads and writes are two separate MCP servers
**Decision:** `netops-mcp` serves the nine read tools; `netops-mcp --writes` serves only the two write tools. The agent investigates against the first. The `execute` node starts the second after a human approved something, and closes it again.
**Alternatives:** one server with all eleven tools, and the guardrail as the only barrier; one server that checks an approval token.
**Why:** until someone says yes, no process that could change the NMS is running. The guardrail still checks every call, so a bug in one layer is caught by the other. The cost is starting a second process, about a second, once per approved run.

## 2026-12-22 — Code builds the write actions, not the model
**Decision:** `agent/actions.py` turns a finished report into actions: one ticket per root cause, then one acknowledgement of the cascade. The model never sees the write tools. No action is proposed when there is no root cause or when the report names an ID no tool returned.
**Alternatives:** let the model call the write tools and pause on each call.
**Why:** text injected into an alarm has no write call to hijack, and the arguments are predictable. We lose flexibility (the model cannot suggest acknowledging only some alarms), which is fine with two write tools. The ticket summary still contains model text, so the person approving sees it in full, without terminal control characters.

## 2026-12-22 — Approval is a LangGraph interrupt, per action, and fails closed
**Decision:** the `approval` node calls `interrupt()` with the full list of actions; the caller resumes with `{approved: [positions], approved_by: name}`. An unreadable answer, an unknown position, a blank name or a missing terminal all count as no. If a write fails, the ones after it do not run.
**Alternatives:** asking inside the node with `input()`; one yes/no for everything.
**Why:** with an interrupt the graph does not care who asks: the CLI does today, the API will on Day 7. State is checkpointed in memory, so a paused run is lost if the process ends; Day 7 can swap in a stored checkpointer. Actions stop at the first failure so that alarms are not acknowledged for a ticket that does not exist.

## 2026-12-22 — `approved_by` is a required argument of every write tool
**Decision:** the write tools' input models need a non-blank `approved_by`, which only the `execute` node fills in. Acknowledgements and ticket evidence go in their own tables (`alarm_acks`, `ticket_alarms`).
**Why:** a record without a name cannot be made. New tables rather than new columns, because the schema script is all `IF NOT EXISTS`, so scenario databases made before today work without regenerating them.

## 2026-12-22 — Runbook index in memory by default, Qdrant server optional
**Decision:** use `qdrant-client`, which can also run in memory. The index is built on the first search; with `QDRANT_URL` set, a server filled by `netops-runbooks ingest` is used instead. `sentence-transformers` is an optional extra (`rag`).
**Alternatives:** Docker Qdrant from the start (§4); Qdrant's on-disk mode, which locks its folder to one process.
**Why:** 15 runbooks embed in a moment, so there is nothing to install, no ingest step to forget and no stale index. Compose on Day 7 only has to set the variable. PyTorch is large, and the rest of the project does not need it.

## 2026-12-22 — One chunk per heading, with the runbook title in the embedded text
**Decision:** split at `##`; embed "title. heading, body"; model `all-MiniLM-L6-v2`; no reranker.
**Alternatives:** fixed-size chunks; a cross-encoder rerank (§9, optional).
**Why:** each section answers one question, and numbered steps stay together. All runbooks have a section called "Act", so without the title those would look alike. Checked with one query per fault type, twice: by fault name the right runbook comes first 7 times out of 7; from a description of the symptoms it is in the top 3 all 7 times and first in 5. That is 14 queries I wrote next to the runbooks, so it shows the search works, not how good it is. A reranker would be more code for a gain we cannot measure yet.

## 2026-12-22 — Runbook search failing is a note, not an error
**Decision:** if the model or Qdrant is not available, `search_runbooks` returns no results and a note saying why.
**Why:** finding the root cause does not depend on runbooks, so a missing one should not cost the agent a retry or the run.

## 2026-12-22 — The contract for the five remaining fault types
**Decision:** stubs in `sim/faults.py`, contract tests in `tests/test_faults_contract.py`. "Impacted" now means every service a fault touches: down, flapping or degraded. Laser degradation blames the transmitting port although the far end raises the alarm. A flapping link leaves only cleared loss-of-signal alarms, so the cause is in the history. Faults describe KPI effects as `KpiChange` entries, which the scenario writer applies.
**Alternatives:** each fault writes its own KPI rows.
**Why:** a fault model stays a description of what happens, and sampling and noise are handled in one place. The definitions are choices, not facts; the tests are the place to change them.

## 2026-12-22 — Noise stays away from the fault and never contradicts a KPI
**Decision:** background alarms are minor or warning, only on elements the fault did not touch, with causes no fault uses and that we keep no KPI for. 2-4 (light) or 15-30 (heavy), 40% already cleared. Noise and the new traffic KPIs have their own random streams.
**Why:** noise should be possible to rule out with the tools. A "CPU high" alarm beside a normal CPU series would be a trick question. Separate streams keep each seed's Day 1 alarms and KPIs exactly as they were, and give the same fault with and without noise.
