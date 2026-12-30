# ProcurementOS AI

**Autonomous B2B restaurant procurement platform** — multilingual ordering, MCP,
demand forecasting, constrained optimization, approval-bound transactions,
evaluations, guardrails and a tenant-scoped web console.

> **Independent prototype.** Inspired by the publicly documented business model
> of Swiggy Assure. Not a Swiggy product, not an authorized integration. All
> data, tenants, prices, orders and payments are synthetic and simulated.

## What it does

A restaurant purchase manager types a request (Hinglish or English):

> "Kal lunch aur dinner mila ke 250 customers expected hain. Nearby ek event bhi
> hai. 20 kilo pyaz aur 10 kilo tamatar definitely chahiye. Budget ₹25,000 se
> zyada nahi. Jo rice last time liya tha wahi lena."

The system parses intent (customer-stated covers kept **separate** from ML
forecast), resolves SKUs, forecasts menu-item demand with LightGBM quantile
models, converts recipes to ingredient demand, computes FEFO-eligible
replenishment, and solves a **HiGHS MILP** for feasible pack quantities under
the budget. It issues an immutable quote (canonical JSON + SHA-256 digest),
requires an **authorized approver** to bind that exact digest, then executes
the simulated order atomically — stock reservation, budget reservation,
idempotency key, audit trail, outbox event — in one transaction.

The LLM never owns money, inventory, permissions or execution. Every sensitive
write revalidates server-side.

## Quick start

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-lock.txt
.venv\Scripts\python -m uvicorn procurement.api.app:app --port 8500
# console: http://127.0.0.1:8500/app/     API: http://127.0.0.1:8500/docs
```

No API keys needed — the default "LLM" is a deterministic fixture parser, fully
offline and reproducible.

Demo users (act-as switcher in the header): `user_priya_mgr` (requester,
tenant_a), `user_ravi_owner` (approver, tenant_a), `user_kiran_mgr`
(requester, tenant_b), `user_meera_appr` (multi-outlet approver, tenant_b).

## Verified results (actual runs, 2026-12-28/29)

| Check | Result |
|---|---|
| pytest (unit + integration + security) | **54 passed** |
| Offline eval suite (150 versioned cases, 7 families) | **150/150 pass** |
| Forecast vs seasonal-naive (4-fold rolling origin, outlet_a1) | WAPE **0.204 vs 0.290**, MAE 12.2 vs 17.2 |
| Golden replenishment fixture | net 19 kg → 4 packs, ₹800 line, surplus 1 kg — exact |
| Optimizer vs brute force (tiny case) | identical pack count and cost |
| MCP handshake (3 servers, stdio, official SDK 2.4.1) | init → list_tools → call_tool verified |
| Concurrency | at most available stock reserved across concurrent buyers |
| Cross-tenant | quote/order/profile reads return `not_found` cross-tenant |

Reproduce:

```powershell
.venv\Scripts\python -m pytest tests -q
.venv\Scripts\python -m procurement.evals.runner
```

## Architecture (implemented)

```
webapp (SPA) ── FastAPI (/api/v1/*) ── Orchestrator (state machine)
                    │                       ├─ FixtureParser (LLM adapter, offline)
                    │                       ├─ CatalogResolver (aliases+fuzzy, clarify-not-guess)
                    │                       ├─ Forecasting (LightGBM quantiles P10/P50/P90)
                    │                       ├─ Replenishment (FEFO usable stock, golden rule)
                    │                       └─ Optimizer (HiGHS MILP + independent checker)
                    ├─ QuoteService (immutable lines, digest)
                    └─ OrderService (BEGIN IMMEDIATE, approval binding,
                                     idempotency, stock+budget reservation, outbox)
MCP servers (3 stdio processes: catalog / inventory / ordering)
  — write tool create_approved_order revalidates server-side
SQLite (WAL) — Postgres-swappable via DATABASE_URL
```

## Safety model (what the tests enforce)

- **Exact-quote approval binding**: approval stores the quote digest; execution
  re-derives the digest and recomputes prices — any drift ⇒ `REQUOTE_REQUIRED`.
- **Idempotency**: same key + same payload ⇒ same order; same key + different
  payload ⇒ conflict; replayed approval with a new key ⇒ `approval_consumed`.
- **Role separation**: requesters cannot approve; approval limits enforced.
- **Stock integrity**: reservations only inside the write transaction; expired
  and quality-held batches are never counted usable (FEFO).
- **Tenancy**: every read path filters tenant; cross-tenant == not found.
- **Injection resistance**: prompt text can never grant authorization; orders
  require a durable `Approval` row granted by an authorized role.
- **No silent substitutions**: ambiguous or weak-confidence catalog matches ask
  for clarification; branded requests resolve to the exact SKU.

## Repo map

```
procurement/
  domain/        money (int paise), quantity (base units), state machine
  data/          deterministic synthetic generator (2 tenants, 27 SKUs, 180 days)
  db/            SQLAlchemy schema + seeder
  services/      catalog resolver, quotes, replenishment, orders (transactional)
  forecasting/   LightGBM quantile service + backtests
  optimization/  HiGHS MILP solver + independent feasibility checker
  mcp_servers/   harness + 3 stdio servers + async client pool
  orchestration/ fixture parser (LLM adapter) + workflow orchestrator
  evals/         dataset builder + runner (150 cases)
  api/           FastAPI app
webapp/          build-free SPA served by FastAPI at /app
tests/           unit, integration (concurrency), security (hard gates)
evaluations/     datasets + reports
docs/            discovery, architecture, ADRs, security, runbooks
scripts/         demo, seed, reset
```

## Status & limitations (honest)

See [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md). Highlights: SQLite
instead of Postgres (swappable URL, WAL + `BEGIN IMMEDIATE` for the invariants
that need a real database transaction); fixture parser instead of a live LLM
(adapters exist, opt-in); voice/PDF ingestion not implemented (P1); single-node
deployment only; no real payment, supplier or WhatsApp integration — by design.

## Public-data disclaimer

Built from public information about Swiggy Assure (public app listing, public
job posting, accessed 2026-12-28) plus original synthetic data. No private
endpoints, credentials, internal systems or proprietary data were used.
