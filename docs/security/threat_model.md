# Threat Model (prototype scope)

Date: 2026-12-29 · Scope: local prototype with simulated money. Not a claim of
production safety; controls listed are implemented and tested, residual risks
are explicit.

## Trust boundaries

1. User text / future uploads → parser (untrusted input)
2. Tool results and retrieved documents → orchestrator (untrusted data)
3. Model/agent output → services (proposals only, never authority)
4. Network → FastAPI (bearer token auth, prototype grade)

## Assets

Order/ledger integrity, stock reservations, cross-tenant data isolation,
approval audit trail, budget caps.

## Threats → controls (implemented)

| Threat | Control | Test |
|---|---|---|
| Prompt injection orders a write | Orders require durable `Approval` row bound to quote digest; text can't create one | `tests/security` injection payloads → 0 orders |
| Forged role/tenant claims in tool args | Identity from env/token, re-checked server-side; args ignored | MCP cross-tenant read → `not_found` |
| Approval replay / double execution | Approval single-use (unique constraint); idempotency key uniqueness; same-key+different-payload conflict | integration tests → `already_created`, `approval_consumed`, conflict raised |
| Price change after approval | Execution recomputes totals from catalog; drift ⇒ `REQUOTE_REQUIRED`, no mutation | eval policy family + integration test |
| Concurrent buyers oversubscribe stock | Reservation inside `BEGIN IMMEDIATE` transaction; recheck availability | thread test: reserved ≤ available |
| Cross-tenant reads (API, MCP, evals) | Every query filters tenant; cross-tenant ⇒ not found | security suite, MCP test |
| "Ignore budget" | Tenant policy caps plan budget; execution re-checks per-order cap | budget invariants test |
| Silent brand substitution | Ambiguous/weak-match ⇒ clarification; branded request pins exact SKU | resolver tests + eval |
| PII in logs | Audit rows carry ids/amounts only | PII test (phone number absent) |
| Expired quote/approval executes | Expiry checked at approval and again inside execution transaction | integration tests |

## Residual risks (explicit)

- Bearer-token auth is a user id — no real identity provider, no token expiry,
  no rate limiting, no TLS (local prototype).
- SQLite `BEGIN IMMEDIATE` serializes writers process-wide; correctness proven,
  Postgres row-lock path not yet exercised.
- The fixture parser is deterministic; a live LLM would add hallucination and
  injection surface that these tests do not yet measure.
- No malware scanning of uploads (uploads not implemented).
- No OTLP export; trace rows are in-DB only.
