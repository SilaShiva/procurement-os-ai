# Implementation Status

Updated: 2026-12-29. All claims below reflect actual runs on this machine
(Windows 11, Python 3.14.7). Nothing on this page is aspirational; planned
work is explicitly marked.

## Verified now

| Area | Status | Evidence (command → result) |
|---|---|---|
| Domain core (money/quantity/state machine) | done | `pytest tests/unit -q` → 32 passed |
| Synthetic data generator (deterministic) | done | build twice → byte-identical JSON |
| Schema + seeder (SQLite WAL) | done | `python -m procurement.db.seed` → 27 SKUs, 2 tenants, 2700 demand rows |
| Replenishment golden fixture | done | net 19 kg → 4 packs, ₹800, surplus 1 kg (exact ints) |
| HiGHS MILP optimizer + independent checker | done | golden/infeasible/substitution/unmet tests pass; brute-force match |
| LightGBM quantile forecast + backtest | done | WAPE 0.204 vs seasonal-naive 0.290 (4 folds) |
| Quote digest + approval binding | done | wrong digest / expired / replay all rejected |
| Atomic order execution + idempotency | done | same key → `already_created`; new key → `approval_consumed` |
| Concurrency (two buyers, one stock pool) | done | reservations ≤ available (thread test, real DB file) |
| MCP: 3 stdio servers, real SDK 2.4.1 handshake | done | init → list_tools → call_tool; cross-tenant tool reads denied |
| FastAPI (sessions, plans, quotes, approvals, orders, traces) | done | TestClient end-to-end: create→approve→order→replay→404 cross-tenant |
| Web console (SPA, live APIs) | done | served at `/app/`; order flow clickable |
| Security suite (injection, tenancy, budget, substitution, PII) | done | 9 passed — hard gates, zero tolerance |
| Eval dataset (150 cases, 7 families, versioned) | done | `python -m procurement.evals.build_dataset` |
| Offline eval run | done | **150/150 pass** (`python -m procurement.evals.runner`) |

## Not implemented (honest)

- **Live LLM providers** — adapters are stubbed for opt-in config; all numbers
  above come from the deterministic fixture parser. No live-model eval was run
  (no credentials on this machine).
- **Postgres** — SQLite only on this machine (no Docker/Postgres available).
  `make_engine` accepts a `DATABASE_URL`; the order service uses
  `BEGIN IMMEDIATE` on SQLite and expects `SELECT … FOR UPDATE` semantics on
  Postgres (not yet exercised).
- **Voice / PDF / image ingestion (P1)** — not started.
- **Reorder-from-history UI, multi-outlet views (P1)** — data + service support
  exists; UI pages not built.
- **Supply-side analytics (P1)** — not started.
- **Docker/Terraform/CI** — Docker unavailable on this machine; no containers
  were built or tested. GitHub Actions workflow authored but not executed here.
- **OpenTelemetry export** — trace rows persist to `trace_events` in-DB; no OTLP
  collector integration.
- **Alembic migrations** — `create_all` only.
- **Load testing** — none; the concurrency tests are correctness tests, not
  performance evidence.

## Security limitations

- Demo "auth" is a bearer token of user id — fine for a local prototype, not a
  production identity provider.
- No TLS, no CSRF (SPA uses header auth, not cookies), no rate limiting.
- Threat model in `docs/security/threat_model.md` documents residual risks.

## Next three highest-value improvements

1. Postgres integration: run the same invariant tests against real
   `SELECT … FOR UPDATE` + row-level security.
2. Live-model adapter behind the eval harness with a cost-capped suite, so the
   fixture-parser scores can be compared with a real LLM parser.
3. Alembic migrations + Docker Compose for a clean-room startup test.
