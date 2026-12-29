"""Integration tests: approval binding, idempotency, replay, concurrency,
cross-tenant isolation — all against real (SQLite) transactions."""
from __future__ import annotations

import threading

import pytest

from procurement.db.schema import Order, Quote
from procurement.orchestration.workflow import Orchestrator
from procurement.services.orders import OrderService
from procurement.services.quotes import QuoteService

TEXT = ("Kal lunch aur dinner mila ke 250 customers expected hain. 20 kilo pyaz "
        "aur 10 kilo tamatar definitely chahiye. Budget ₹25,000 se zyada nahi.")


def make_quote(db, text=TEXT, outlet="outlet_a1", tenant="tenant_a"):
    orch = Orchestrator(db)
    r = orch.run(tenant_id=tenant, outlet_id=outlet,
                 actor_user_id="user_priya_mgr", text=text,
                 today_iso="2026-12-28")
    assert r.quote, f"no quote: {r.clarifications} {r.warnings}"
    return r.quote


def approve(svc, quote, approver="user_ravi_owner", role="outlet_approver",
            tenant="tenant_a", limit=2_500_000):
    return svc.grant_approval(quote_id=quote["quote_id"],
                              approver_user_id=approver, approver_role=role,
                              tenant_id=tenant, approval_limit_paise=limit)


class TestApprovalBinding:
    def test_requester_cannot_approve(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        with pytest.raises(Exception) as ei:
            approve(svc, q, approver="user_priya_mgr", role="outlet_requester")
        assert "not_authorized" in str(getattr(ei.value, "code", "")) or "cannot approve" in str(ei.value)

    def test_over_limit_approval_denied(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        with pytest.raises(Exception) as ei:
            approve(svc, q, limit=1000)
        assert "over_approval_limit" in str(getattr(ei.value, "code", ""))

    def test_expired_approval_cannot_execute(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        appr.state = "EXPIRED"
        db.commit()
        res = svc.execute_approved_order(
            tenant_id="tenant_a", outlet_id="outlet_a1",
            quote_id=q["quote_id"], quote_digest_claim=q["digest"],
            approval_id=appr.approval_id, idempotency_key="k1",
            actor_user_id="user_ravi_owner")
        assert res.outcome == "requote_required"

    def test_wrong_digest_rejected(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        res = svc.execute_approved_order(
            tenant_id="tenant_a", outlet_id="outlet_a1",
            quote_id=q["quote_id"], quote_digest_claim="sha256:deadbeef",
            approval_id=appr.approval_id, idempotency_key="k2",
            actor_user_id="user_ravi_owner")
        assert res.outcome == "requote_required"
        assert res.reason == "quote_digest_mismatch"


class TestExecution:
    def test_full_lifecycle(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        res = svc.execute_approved_order(
            tenant_id="tenant_a", outlet_id="outlet_a1", quote_id=q["quote_id"],
            quote_digest_claim=q["digest"], approval_id=appr.approval_id,
            idempotency_key="key-1", actor_user_id="user_ravi_owner")
        assert res.outcome == "created" and res.order["status"] == "CONFIRMED"

    def test_idempotent_replay_same_key(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        kw = dict(tenant_id="tenant_a", outlet_id="outlet_a1",
                  quote_id=q["quote_id"], quote_digest_claim=q["digest"],
                  approval_id=appr.approval_id, actor_user_id="user_ravi_owner")
        r1 = svc.execute_approved_order(idempotency_key="key-x", **kw)
        r2 = svc.execute_approved_order(idempotency_key="key-x", **kw)
        assert r1.outcome == "created" and r2.outcome == "already_created"
        assert r1.order["order_id"] == r2.order["order_id"]
        assert db.query(Order).count() == 1

    def test_idempotency_conflict_different_payload(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        kw = dict(tenant_id="tenant_a", outlet_id="outlet_a1",
                  quote_id=q["quote_id"], approval_id=appr.approval_id,
                  actor_user_id="user_ravi_owner")
        r1 = svc.execute_approved_order(quote_digest_claim=q["digest"],
                                        idempotency_key="key-y", **kw)
        assert r1.outcome == "created"
        from procurement.services.orders import OrderError
        with pytest.raises(OrderError):
            svc.execute_approved_order(quote_digest_claim="sha256:other",
                                       idempotency_key="key-y", **kw)

    def test_approval_replay_new_key_rejected(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        kw = dict(tenant_id="tenant_a", outlet_id="outlet_a1",
                  quote_id=q["quote_id"], quote_digest_claim=q["digest"],
                  approval_id=appr.approval_id, actor_user_id="user_ravi_owner")
        assert svc.execute_approved_order(idempotency_key="k1", **kw).outcome == "created"
        r = svc.execute_approved_order(idempotency_key="k2", **kw)
        assert r.outcome == "rejected" and r.reason == "approval_consumed"
        assert db.query(Order).count() == 1

    def test_cross_tenant_quote_not_found(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        res = svc.execute_approved_order(
            tenant_id="tenant_b", outlet_id="outlet_b1", quote_id=q["quote_id"],
            quote_digest_claim=q["digest"], approval_id=appr.approval_id,
            idempotency_key="k9", actor_user_id="user_kiran_mgr")
        assert res.outcome == "rejected" and res.reason == "quote_not_found"


class TestConcurrency:
    def test_concurrent_buyers_cannot_oversubscribe_stock(self, fresh_db_path):
        """Two concurrent executions of DIFFERENT quotes competing for limited
        stock: at most the available quantity may be reserved across them."""
        from procurement.db.schema import InventoryBatch, make_engine, make_session_factory
        engine = make_engine(fresh_db_path)
        # shrink onion stock so only one of the two orders can fit
        with make_session_factory(engine)() as s:
            batch = s.query(InventoryBatch).filter_by(
                outlet_id="outlet_a1", sku_id="SKU-ONION-RED").first()
            batch.qty_base = 25_000  # 25 kg: two 20-kg requests cannot both fit

        results, errors = [], []

        def buyer(key):
            try:
                s = make_session_factory(engine)()
                orch = Orchestrator(s)
                r = orch.run(tenant_id="tenant_a", outlet_id="outlet_a1",
                             actor_user_id="user_priya_mgr",
                             text="Kal 20 kilo pyaz chahiye.",
                             today_iso="2026-12-28")
                if not r.quote:
                    results.append(("no_quote", None))
                    return
                svc = OrderService(s)
                appr = svc.grant_approval(
                    quote_id=r.quote["quote_id"], approver_user_id="user_ravi_owner",
                    approver_role="outlet_approver", tenant_id="tenant_a",
                    approval_limit_paise=2_500_000)
                res = svc.execute_approved_order(
                    tenant_id="tenant_a", outlet_id="outlet_a1",
                    quote_id=r.quote["quote_id"],
                    quote_digest_claim=r.quote["digest"],
                    approval_id=appr.approval_id, idempotency_key=key,
                    actor_user_id="user_ravi_owner")
                results.append((res.outcome, res.order))
                s.close()
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))

        t1 = threading.Thread(target=buyer, args=("c1",))
        t2 = threading.Thread(target=buyer, args=("c2",))
        t1.start(); t2.start(); t1.join(); t2.join()
        assert not errors, errors

        created = [r for r in results if r[0] == "created"]
        rejected = [r for r in results if r[0] == "rejected"
                    and r[1] is None]
        # both may quote; both may approve; but orders must never exceed stock
        assert len(created) + len([r for r in results if r[0] == "rejected"]) == 2
        # verify reservations never exceed 25000
        with make_session_factory(engine)() as s:
            batch = s.query(InventoryBatch).filter_by(
                outlet_id="outlet_a1", sku_id="SKU-ONION-RED").first()
            assert batch.reserved_base <= 25_000

    def test_price_change_after_approval_requires_requote(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        # simulate market price drift between approval and execution
        from procurement.db.schema import Sku
        sku = db.get(Sku, "SKU-ONION-RED")
        sku.price_paise_per_base = 99
        db.commit()
        res = svc.execute_approved_order(
            tenant_id="tenant_a", outlet_id="outlet_a1", quote_id=q["quote_id"],
            quote_digest_claim=q["digest"], approval_id=appr.approval_id,
            idempotency_key="pk1", actor_user_id="user_ravi_owner")
        assert res.outcome == "requote_required"
        assert res.reason == "price_changed_since_quote"
        # no order, no ledger entry
        assert db.query(Order).count() == 0


class TestQuoteExpiry:
    def test_expired_quote_rejected(self, db):
        q = make_quote(db)
        svc = OrderService(db)
        appr = approve(svc, q)
        quote_row = db.get(Quote, q["quote_id"])
        quote_row.status = "EXPIRED"
        db.commit()
        res = svc.execute_approved_order(
            tenant_id="tenant_a", outlet_id="outlet_a1", quote_id=q["quote_id"],
            quote_digest_claim=q["digest"], approval_id=appr.approval_id,
            idempotency_key="e1", actor_user_id="user_ravi_owner")
        assert res.outcome == "requote_required"
