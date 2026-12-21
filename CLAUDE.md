<!-- Project: Network Alert Triage Agent -->
# CLAUDE.md — Instructions for Claude Code

Read this file first, then `docs/PLAN.md`, which is the source of truth for scope and design (section numbers below refer to it).

- **I need to explain every part of this project in an interview.** Explain design choices as we go, keep code readable over clever, and log every significant decision in `DECISIONS.md` (one entry: date, decision, alternatives, why).
- Work in small steps that each end with passing tests. Run `pytest` before saying a step is done.
- Ask me before adding a dependency not listed in §4 of `docs/PLAN.md`.
- Library APIs (LangGraph, the MCP Python SDK, langchain-mcp-adapters, google-genai) change often. Check the installed version's docs or source before writing code against them; don't rely on memory.
- Never call write tools (tickets, acknowledgements) without the approval gate. This is a design rule, not just a test.
- All data is synthetic. Never add real vendor names, real customer names or real IPs.
- Keep secrets in `.env` (git-ignored). Never commit API keys.

## Who writes what

- **I write the core logic myself:** the fault cascades (`sim/faults.py`), the rule-based baseline (`eval/baselines.py`), the evaluation metrics (`eval/metrics.py`) and the guardrails (`agent/guardrails.py`).
- **Claude Code writes the scaffolding** around them (packaging, schema, data plumbing, tool wrappers, MCP server, API, tests for its own code), **explains the key lines** of what it writes, and **summarises each session's changes**.
- For the parts I own, Claude Code may set up stubs, signatures, docstrings and tests that define the contract, review my code and answer questions, but does not write the implementation.
- **Exception:** the Day 1 fault cascades (fibre cut, node power failure) were written by Claude Code before this split; I review and adopt them. Later fault types are mine.
- **Commit in small steps**, each with passing tests, so the history shows real progress.
