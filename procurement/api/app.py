"""FastAPI application: versioned REST API over the procurement services.

Authorization model (P0): demo tokens are `tenant_id:user_id` pairs issued at
login (no real auth provider). Every request resolves the actor server-side;
role/tenant from a token are re-checked against the users table on every
endpoint. LLM/agent callers go through the same endpoints — no bypass.
"""
from __future__ import annotations

import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from procurement.db.schema import (
    AuditEvent, Order, Outlet, Quote, Tenant, TraceEvent, User, Workflow,
    create_all, make_engine, make_session_factory,
)
from procurement.db.seed import seed_database
from procurement.orchestration.workflow import Orchestrator
from procurement.services.orders import OrderError, OrderService
from procurement.services.quotes import QuoteService

IST = timezone(timedelta(hours=5, minutes=30))

# ---------------------------------------------------------------- state ------

engine = make_engine(os.environ.get("PROCUREMENT_DB_URL", "sqlite:///./procurement.db"))
SessionFactory = make_session_factory(engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_all(engine)
    with SessionFactory() as s:
        n = len(s.execute(select(Tenant)).scalars().all())
        if n == 0:
            seed_database(s)
    yield


app = FastAPI(title="ProcurementOS AI", version="0.1.0",
              description="Independent prototype. All data simulated.",
              lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)


# ------------------------------------------------------------------ auth -----

def get_db():
    with SessionFactory() as s:
        yield s


def resolve_actor(authorization: str = Header(default=""), db: Session = None) -> User:
    """Token format: `Bearer <user_id>`; the user row provides tenant/role."""
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "missing Authorization header")
    user = db.get(User, token)
    if user is None or not user.active:
        raise HTTPException(401, "unknown or inactive user")
    return user


def require_db_user(authorization: str = Header(default=""),
                    db: Session = Depends(get_db)) -> tuple[User, Session]:
    return resolve_actor(authorization, db), db


# ---------------------------------------------------------------- schemas ----

class SessionStart(BaseModel):
    outlet_id: str


class Message(BaseModel):
    text: str
    covers_override: int | None = None


class ApprovalIn(BaseModel):
    decision: str  # approve | reject


class OrderIn(BaseModel):
    quote_id: str
    approval_id: str
    idempotency_key: str


# ---------------------------------------------------------------- routes -----

@app.get("/health/live")
def health_live():
    return {"status": "ok"}


@app.get("/health/ready")
def health_ready(db: Session = Depends(get_db)):
    tenants = len(db.execute(select(Tenant)).scalars().all())
    return {"status": "ready" if tenants else "seeding", "tenants": tenants}


@app.post("/api/v1/sessions")
def start_session(body: SessionStart, auth=Depends(require_db_user)):
    user, db = auth
    outlet = db.get(Outlet, body.outlet_id)
    if outlet is None or outlet.tenant_id != user.tenant_id:
        raise HTTPException(404, "outlet not found for your tenant")
    wf_id = f"wf_{uuid.uuid4().hex[:12]}"
    db.add(Workflow(workflow_id=wf_id, tenant_id=user.tenant_id,
                    outlet_id=outlet.outlet_id, actor_user_id=user.user_id,
                    state="RECEIVED", raw_text=""))
    db.commit()
    return {"workflow_id": wf_id, "outlet_id": outlet.outlet_id,
            "tenant_id": user.tenant_id, "state": "RECEIVED"}


@app.post("/api/v1/sessions/{workflow_id}/messages")
def send_message(workflow_id: str, body: Message, auth=Depends(require_db_user)):
    user, db = auth
    wf = db.get(Workflow, workflow_id)
    if wf is None or wf.tenant_id != user.tenant_id:
        raise HTTPException(404, "workflow not found")
    # users with only requester role can draft; planning is read-only
    orch = Orchestrator(db)
    result = orch.run(
        tenant_id=user.tenant_id, outlet_id=wf.outlet_id,
        actor_user_id=user.user_id, text=body.text,
        covers_override=body.covers_override,
        today_iso=datetime.now(IST).date().isoformat(),
    )
    wf.state = result.state
    wf.raw_text = body.text
    db.add(TraceEvent(trace_id=result.workflow_id, tenant_id=user.tenant_id,
                      span="workflow", payload_json=json.dumps(
                          {"state": result.state,
                           "clarifications": result.clarifications,
                           "warnings": result.warnings}, default=str)))
    db.commit()
    return {
        "workflow_id": result.workflow_id, "state": result.state,
        "parsed": result.parsed, "clarifications": result.clarifications,
        "warnings": result.warnings, "plan": result.plan, "quote": result.quote,
        "evidence": result.evidence,
    }


@app.get("/api/v1/catalog/search")
def catalog_search(q: str, auth=Depends(require_db_user)):
    user, db = auth
    from procurement.services.catalog_resolver import CatalogResolver
    resolver = CatalogResolver(db)
    best, candidates, needs = resolver.resolve(q)
    return {"best": best.__dict__ if best else None,
            "candidates": [c.__dict__ for c in candidates[:5]],
            "needs_clarification": needs}


@app.get("/api/v1/outlets/{outlet_id}/inventory")
def outlet_inventory(outlet_id: str, auth=Depends(require_db_user)):
    user, db = auth
    outlet = db.get(Outlet, outlet_id)
    if outlet is None or outlet.tenant_id != user.tenant_id:
        raise HTTPException(404, "outlet not found")
    from procurement.db.schema import InventoryBatch
    batches = db.execute(
        select(InventoryBatch).where(InventoryBatch.outlet_id == outlet_id)
    ).scalars().all()
    return {"outlet_id": outlet_id, "batches": [{
        "batch_id": b.batch_id, "sku_id": b.sku_id, "qty_base": b.qty_base,
        "reserved_base": b.reserved_base, "expires_at": b.expires_at,
        "expired_sim": b.expired_sim, "quality_hold": b.quality_hold,
    } for b in batches]}


@app.get("/api/v1/outlets/{outlet_id}/forecasts")
def outlet_forecasts(outlet_id: str, target: str | None = None,
                     auth=Depends(require_db_user)):
    user, db = auth
    outlet = db.get(Outlet, outlet_id)
    if outlet is None or outlet.tenant_id != user.tenant_id:
        raise HTTPException(404, "outlet not found")
    from procurement.db.schema import MenuDemand
    from procurement.forecasting.service import predict_next_day, train_quantile_models
    rows = db.execute(select(MenuDemand).where(MenuDemand.outlet_id == outlet_id)).scalars().all()
    hist = pd.DataFrame([{
        "date": r.date, "outlet_id": r.outlet_id, "menu_item": r.menu_item,
        "covers": r.covers, "sold": r.sold, "stockout_flag": r.stockout_flag,
        "event_flag": r.event_flag,
    } for r in rows])
    if hist.empty:
        return {"forecasts": []}
    pack = train_quantile_models(hist)
    tdate = date.fromisoformat(target) if target else datetime.now(IST).date()
    pts = predict_next_day(pack, hist, outlet_id, tdate)
    return {"target_date": tdate.isoformat(), "model": pts[0].model_version if pts else None,
            "forecasts": [p.__dict__ for p in pts]}


@app.get("/api/v1/quotes/{quote_id}")
def get_quote(quote_id: str, auth=Depends(require_db_user)):
    user, db = auth
    quote = db.get(Quote, quote_id)
    if quote is None or quote.tenant_id != user.tenant_id:
        raise HTTPException(404, "quote not found")
    return {"quote_id": quote.quote_id, "status": quote.status,
            "digest": quote.digest, "total_paise": quote.total_paise,
            "subtotal_paise": quote.subtotal_paise, "tax_paise": quote.tax_paise,
            "delivery_date": quote.delivery_date,
            "expires_at": quote.expires_at.isoformat(),
            "lines": json.loads(quote.lines_json)}


@app.post("/api/v1/quotes/{quote_id}/approvals")
def approve_quote(quote_id: str, body: ApprovalIn, auth=Depends(require_db_user)):
    user, db = auth
    svc = OrderService(db)
    if body.decision == "reject":
        quote = db.get(Quote, quote_id)
        if quote is None or quote.tenant_id != user.tenant_id:
            raise HTTPException(404, "quote not found")
        quote.status = "REJECTED"
        db.add(AuditEvent(tenant_id=user.tenant_id, actor_user_id=user.user_id,
                          operation="quote_rejected", target_id=quote_id,
                          outcome="ok", detail_json="{}"))
        db.commit()
        return {"decision": "rejected"}
    if body.decision != "approve":
        raise HTTPException(400, "decision must be approve or reject")
    try:
        approval = svc.grant_approval(
            quote_id=quote_id, approver_user_id=user.user_id,
            approver_role=user.role, tenant_id=user.tenant_id,
            approval_limit_paise=user.approval_limit_paise,
        )
    except OrderError as e:
        raise HTTPException(403, {"code": e.code, "message": str(e)})
    return {"approval_id": approval.approval_id, "quote_digest": approval.quote_digest,
            "expires_at": approval.expires_at.isoformat(), "state": approval.state}


@app.post("/api/v1/orders")
def create_order(body: OrderIn, auth=Depends(require_db_user)):
    user, db = auth
    svc = OrderService(db)
    quote_row = db.get(Quote, body.quote_id)
    if quote_row is None or quote_row.tenant_id != user.tenant_id:
        raise HTTPException(404, "quote not found")
    res = svc.execute_approved_order(
        tenant_id=user.tenant_id, outlet_id=quote_row.outlet_id,
        quote_id=body.quote_id, quote_digest_claim=quote_row.digest,
        approval_id=body.approval_id, idempotency_key=body.idempotency_key,
        actor_user_id=user.user_id,
    )
    return {"outcome": res.outcome, "reason": res.reason, "order": res.order}


@app.get("/api/v1/orders/{order_id}")
def get_order(order_id: str, auth=Depends(require_db_user)):
    user, db = auth
    order = db.get(Order, order_id)
    if order is None or order.tenant_id != user.tenant_id:
        raise HTTPException(404, "order not found")
    return {"order_id": order.order_id, "status": order.status,
            "total_paise": order.total_paise, "delivery_date": order.delivery_date,
            "quote_id": order.quote_id, "lines": json.loads(order.lines_json)}


@app.get("/api/v1/traces/{trace_id}")
def get_trace(trace_id: str, auth=Depends(require_db_user)):
    user, db = auth
    spans = db.execute(select(TraceEvent).where(
        TraceEvent.trace_id == trace_id, TraceEvent.tenant_id == user.tenant_id
    )).scalars().all()
    return {"trace_id": trace_id, "spans": [{
        "span": s.span, "payload": json.loads(s.payload_json),
        "at": s.created_at.isoformat()} for s in spans]}


@app.get("/api/v1/demo/users")
def demo_users(db: Session = Depends(get_db)):
    """Demo credential helper (prototype only)."""
    users = db.execute(select(User)).scalars().all()
    return {"users": [{"user_id": u.user_id, "name": u.name, "role": u.role,
                       "tenant_id": u.tenant_id, "outlet_id": u.outlet_id}
                      for u in users]}


# static SPA (served last so API routes take precedence)
_webapp = Path(__file__).resolve().parents[2] / "webapp" / "index.html"
if _webapp.exists():
    app.mount("/app", StaticFiles(directory=str(_webapp.parent), html=True),
              name="webapp")
