# Customer Discovery (synthetic, hypothesis — NOT real interviews)

Date: 2026-12-28. **These are simulated personas built for design, not
evidence of real customer conversations and not a claim of a real pilot.**

## Persona 1 — Independent restaurant ("Spice Route Kitchen", tenant_a)

- JTBD: keep the kitchen stocked within a daily budget; owner approves every order.
- Current workflow: handwritten list each evening, phone to supplier, no stock
  record; emergency purchases when 86s happen.
- Pain: 250-cover days (events) break the routine; rice brand consistency
  matters to the menu.
- Proposed value: event-aware suggestion + budget-constrained basket + previous-
  order brand fidelity ("jo rice last time liya tha wahi lena").
- Acceptance tests: explicit quantities never silently altered; covers figure
  labelled customer-stated; quote needs owner approval (requester can't approve).

## Persona 2 — Multi-outlet chain ("Dosa Junction Foods", tenant_b)

- JTBD: centralized purchasing across 2 outlets with role separation.
- Current workflow: outlet managers WhatsApp lists to a central approver.
- Pain: budget per order, per outlet; approver wants one place to approve.
- Proposed value: requester/approver split enforced by the system, outlet-level
  isolation, aggregate budget policy.
- Acceptance tests: outlet_b manager cannot read tenant_a data; multi-outlet
  approver (Meera) can approve; Sanjay (outlet_b2 requester) cannot approve.

## Persona 3 — Cloud kitchen (simulated, not seeded as a tenant)

- JTBD: forecast-driven batch cooking; low tolerance for waste.
- Assumption: recipes drive most of the order; explicit lists are rare.
- Deferred from P0: recipe-driven-only flow is served by the same planner
  (suggestion mode) but no dedicated tenant fixture yet.

## Stakeholder map (simulated)

Owner (approver) · Purchase manager (requester) · Chef (recipe owner) ·
B2B account manager (P1) · Warehouse ops (P1) · Finance (policy owner) ·
FDE/platform (this repo).

## Non-goals for P0

Real payments, real supplier integration, WhatsApp, voice/PDF, ERP adapters.

## Open questions / risks

- Stock-count accuracy at outlets (simulated staleness only).
- Substitution consent UX beyond the console (needs customer input).
- Trust in forecasts during event days (kept as separate scenario override).
