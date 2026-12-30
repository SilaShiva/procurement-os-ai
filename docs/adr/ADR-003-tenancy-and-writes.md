# ADR-003: Tenancy, approval binding and the single write path

Date: 2026-12-28 · Status: accepted

## Decision

1. **Identity is server-side.** MCP tool arguments can never set tenant, role
   or approver. MCP servers read identity from environment variables set by the
   trusted launcher; the API resolves the user row from the bearer token and
   re-checks role on every call.
2. **One write path.** Both the REST API and the MCP `create_approved_order`
   tool call `OrderService.execute_approved_order`. There is no bypass.
3. **Execution contract** (all inside one transaction, SQLite
   `BEGIN IMMEDIATE`):
   load quote+approval from canonical storage → digest equality (claim ==
   quote == approval) → status/expiry → approval GRANTED → price recomputation
   from catalog → FEFO stock reservation → tenant budget check → consume
   approval → insert order + ledger + idempotency record + audit + outbox.
   Any failure rolls everything back.
4. **Idempotency**: `(tenant_id, idempotency_key)` unique. Same key + same
   payload → return the original order; different payload → hard conflict.
   Approval is single-use (unique `approval_id` on orders).
5. **Cross-tenant == not found** on every read path, so existence is not
   leaked.

## Why this shape

The dangerous failure mode in agentic commerce is a plausible-sounding model
output becoming a transaction. Making the durable approval row — bound to the
exact quote digest, granted by a checked role — the only gateway, and making
the order service the only code that can touch stock/ledger, converts "the LLM
said so" from a risk into an impossibility.
