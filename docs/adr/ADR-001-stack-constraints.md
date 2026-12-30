# ADR-001: Stack selection under environment constraints

Date: 2026-12-28 · Status: accepted

## Context

Target stack in the master prompt assumed Docker + Postgres + OR-Tools +
Next.js. The build machine (verified) has: Python 3.14.7, no Docker, no
Postgres/Redis, npm registry blocked (403 — no Next.js), all direct LLM APIs
blocked. PyPI works; `or-tools` has no Python 3.14 wheel on this proxy.

## Decision

| Layer | Chosen | Why |
|---|---|---|
| DB | SQLite (WAL) via SQLAlchemy, `DATABASE_URL` swap | Only local option; WAL + `BEGIN IMMEDIATE` gives real transactional invariants (concurrency tests run against a file DB, not mocks) |
| Solver | `scipy.optimize.milp` (HiGHS) via `highspy` | Real MILP with integrality + time limits; no binary dependency; CP-SAT unavailable on py3.14 here |
| Frontend | Build-free SPA served by FastAPI at `/app` | npm blocked; zero-build HTML/JS keeps the demo runnable |
| LLM | Deterministic fixture parser default; provider adapters opt-in | Offline, reproducible, no keys; prompt's own "no paid API key" demo requirement |
| MCP | Official `mcp` SDK 2.4.1, `MCPServer`, stdio transport | 2.x renamed FastMCP→MCPServer; `is_error`/`structured_content` snake_case; one ClientSession per asyncio task (anyio cancel-scope affinity) |

## Consequences

- Invariants were proven on SQLite; a Postgres port must re-run the same
  integration tests (documented as next work in IMPLEMENTATION_STATUS.md).
- `listSolvers()` shows no CBC in PuLP 4.4; solver code uses scipy/highspy only.
- Evals labelled "offline fixture" are not live-model quality claims.
