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
**Why:** the new name is not tied to one company or team. `netops` is a generic word for network operations, so the import name can stay, which avoids churn in every import and test.

## 2026-12-21 — Who writes what
**Decision:** I write the fault cascades, rule baseline, evaluation metrics and guardrails. Claude Code writes the scaffolding, explains key lines, summarises each session, and commits in small steps. For my parts, Claude Code may write stubs, signatures and contract tests but not the implementation.
**Why:** these four parts are the core of the project and the ones interviewers will probe; I need to have written them, not just read them. The README says so openly.

## 2026-12-21 — Keep the Day 1 fault cascades written by Claude Code
**Decision:** `sim/faults.py` (fibre cut, node power failure) stays as Claude Code wrote it on Day 1. I review it line by line and own it; the README says so. Fault types added on Day 4 are mine.
**Alternatives:** stub it and rewrite it myself against the existing tests; stub it and keep Claude's version on a side branch.
**Why:** saves a day before the MVP deadline, the code is covered by 42 tests, and the shared `_consequences`/`_raise` structure gives me a pattern to follow for the remaining fault types. Being honest about it in the README matters more than having typed it.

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
