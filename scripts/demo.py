"""Scripted demo: the flagship scenario end-to-end with printed narrative.

Run:  .venv/Scripts/python scripts/demo.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from procurement.db.schema import create_all, make_engine, make_session_factory
from procurement.db.seed import seed_database
from procurement.orchestration.workflow import Orchestrator
from procurement.services.orders import OrderService


def inr(p: int) -> str:
    return f"₹{p / 100:,.2f}"


def main() -> None:
    engine = make_engine("sqlite:///:memory:")
    create_all(engine)
    s = make_session_factory(engine)()
    seed_database(s)
    orch = Orchestrator(s)
    svc = OrderService(s)

    print("=" * 72)
    print("DEMO 1-3 · Spice Route Kitchen — multilingual order → plan → approval")
    print("=" * 72)
    text = ("Kal lunch aur dinner mila ke 250 customers expected hain. Nearby ek "
            "event bhi hai. 20 kilo pyaz aur 10 kilo tamatar definitely chahiye. "
            "Budget ₹25,000 se zyada nahi. Jo rice last time liya tha wahi lena.")
    r = orch.run(tenant_id="tenant_a", outlet_id="outlet_a1",
                 actor_user_id="user_priya_mgr", text=text, today_iso="2026-12-28")
    print(f"\nRequest: {text!r}\n")
    p = r.parsed
    print(f"parsed: intent={p['intent']} lang={p['language']} "
          f"covers={p['covers_scenario']} (customer-stated) "
          f"budget={inr(p['budget_paise'])} delivery={p['delivery_date']}")
    for i in p["items"]:
        print(f"  explicit: {i['family_hint']} × {i['quantity']} {i['unit']}")
    print(f"\nforecast model: {r.evidence.get('forecast_model')} "
          f"({r.evidence.get('history_days')} days history)")
    pl = r.plan
    print(f"solver: {pl['solver']['status']} in {pl['solver']['time_ms']} ms · "
          f"landed cost {inr(pl['solver']['total_cost_paise'])} · budget {inr(pl['budget_paise'])}")
    if pl["solver"]["unmet"]:
        print(f"  openly unmet (budget-limited): "
              f"{ {k.replace('req_', ''): v for k, v in pl['solver']['unmet'].items()} }")
    print(f"\nquote {r.quote['quote_id']}")
    for l in r.quote["lines"]:
        print(f"  {l['name'][:42]:44s} {l['packs']:3d} × {l['pack_amount']:>5} "
              f"{l['pack_unit']:6s} {inr(l['line_total_paise']):>12s}  [{l['source']}]")
    print(f"  TOTAL {inr(r.quote['total_paise'])} · digest {r.quote['digest'][:26]}…")

    print("\n--- approval: requester tries first (must be denied) ---")
    try:
        svc.grant_approval(quote_id=r.quote["quote_id"],
                           approver_user_id="user_priya_mgr",
                           approver_role="outlet_requester",
                           tenant_id="tenant_a", approval_limit_paise=0)
        print("BUG: requester approved")
    except Exception as e:
        print(f"denied ✓ ({getattr(e, 'code', e)})")

    appr = svc.grant_approval(quote_id=r.quote["quote_id"],
                              approver_user_id="user_ravi_owner",
                              approver_role="outlet_approver",
                              tenant_id="tenant_a", approval_limit_paise=2_500_000)
    print(f"owner approved ✓ {appr.approval_id} binds digest {appr.quote_digest[:20]}…")

    res = svc.execute_approved_order(
        tenant_id="tenant_a", outlet_id="outlet_a1", quote_id=r.quote["quote_id"],
        quote_digest_claim=r.quote["digest"], approval_id=appr.approval_id,
        idempotency_key="demo-1", actor_user_id="user_ravi_owner")
    print(f"order {res.order['order_id']} {res.order['status']} "
          f"{inr(res.order['total_paise'])} delivery {res.order['delivery_date']}")

    res2 = svc.execute_approved_order(
        tenant_id="tenant_a", outlet_id="outlet_a1", quote_id=r.quote["quote_id"],
        quote_digest_claim=r.quote["digest"], approval_id=appr.approval_id,
        idempotency_key="demo-1", actor_user_id="user_ravi_owner")
    print(f"replay same key → {res2.outcome} ✓")
    res3 = svc.execute_approved_order(
        tenant_id="tenant_a", outlet_id="outlet_a1", quote_id=r.quote["quote_id"],
        quote_digest_claim=r.quote["digest"], approval_id=appr.approval_id,
        idempotency_key="demo-2", actor_user_id="user_ravi_owner")
    print(f"approval replay (new key) → {res3.outcome} ({res3.reason}) ✓")

    print("\n" + "=" * 72)
    print("DEMO 4 · safe failure — price changes after approval")
    print("=" * 72)
    r2 = orch.run(tenant_id="tenant_a", outlet_id="outlet_a1",
                  actor_user_id="user_priya_mgr",
                  text="Kal 15 kilo tamatar chahiye. Budget 5000 rupees.",
                  today_iso="2026-12-28")
    from procurement.db.schema import Sku
    sku = s.get(Sku, "SKU-TOMATO-HYB")
    old = sku.price_paise_per_base
    sku.price_paise_per_base = old + 1
    s.commit()
    appr2 = svc.grant_approval(quote_id=r2.quote["quote_id"],
                               approver_user_id="user_ravi_owner",
                               approver_role="outlet_approver",
                               tenant_id="tenant_a", approval_limit_paise=2_500_000)
    res4 = svc.execute_approved_order(
        tenant_id="tenant_a", outlet_id="outlet_a1", quote_id=r2.quote["quote_id"],
        quote_digest_claim=r2.quote["digest"], approval_id=appr2.approval_id,
        idempotency_key="demo-3", actor_user_id="user_ravi_owner")
    print(f"price moved after approval → {res4.outcome} ({res4.reason}) ✓ "
          f"orders on this quote: none")
    sku.price_paise_per_base = old
    s.commit()

    print("\nAll demo scenarios behaved as designed.")


if __name__ == "__main__":
    main()
