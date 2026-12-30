# ADR-002: Money and units are integers; quotes are hashed

Date: 2026-12-28 · Status: accepted

## Decision

- Money is a frozen `Money(paise: int)`. Floats are rejected at construction
  (`MoneyError`); a `from_major` escape hatch exists for display layers only.
  Allocation splits use largest-remainder so parts always sum back exactly.
- Quantities normalize to integer base units (grams / millilitres / count).
  Pack/case/packet units have **no implicit conversion** — they resolve only
  through catalog-backed pack content. `1 L ≠ 1 kg` is enforced structurally.
- Quotes freeze lines as canonical JSON, hash them (`sha256:` prefix), and any
  material change invalidates the quote. Approval stores the digest; order
  execution recomputes the total from current catalog prices and compares —
  drift ⇒ `REQUOTE_REQUIRED`, never silent acceptance.

## Why

The spec's golden fixture demands exact integer money arithmetic; float drift
in a procurement ledger is a compliance failure, not a rounding nuisance.
