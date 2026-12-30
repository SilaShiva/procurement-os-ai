# Architecture (as implemented)

```mermaid
flowchart TD
    U[Web console SPA /app] --> API[FastAPI /api/v1 + auth middleware]
    API --> W[Orchestrator - WorkflowMachine]
    W --> L[FixtureParser - LLM adapter, offline]
    W --> R[CatalogResolver - aliases + fuzzy, clarify-not-guess]
    W --> P[Forecasting - LightGBM P10/P50/P90]
    W --> RP[Replenishment - FEFO usable stock]
    W --> O[Optimizer - HiGHS MILP]
    O --> C[Independent feasibility checker]
    W --> Q[QuoteService - canonical JSON + sha256 digest]
    Q --> A[Approval - role-checked, digest-bound, single-use]
    A --> X[OrderService - BEGIN IMMEDIATE transaction]
    X --> DB[(SQLite WAL / Postgres via DATABASE_URL)]
    Q --> DB
    P --> DB
    R --> DB
    X --> ID[(Idempotency + Outbox + Audit)]
    API -. stdio .-> MCP[MCP servers: catalog / inventory / ordering]
    MCP --> X
    X --> T[(trace_events)]
```

Trust boundaries: user text and tool results are untrusted data; the model
proposes, services decide. The only write path to stock/ledger/orders is
`OrderService.execute_approved_order` — both the REST endpoint and the MCP
write tool call it, so there is no bypass.

Key sequence (happy path):

```mermaid
sequenceDiagram
    participant U as Purchase manager
    participant A as FastAPI
    participant O as Orchestrator
    participant S as Solver/Forecast
    participant Q as QuoteService
    participant V as Approver
    participant X as OrderService
    U->>A: POST /sessions/{id}/messages (text)
    A->>O: run()
    O->>O: parse (fixture LLM) → clarify-not-guess
    O->>S: forecast + replenishment + MILP
    O->>Q: issue quote (freeze lines, digest)
    Q-->>U: itemized quote + evidence + expiry
    V->>A: POST /quotes/{id}/approvals (role-checked)
    A->>X: execute (digest, expiry, price recompute, stock, budget)
    X-->>U: order id + status; replay → already_created
```
