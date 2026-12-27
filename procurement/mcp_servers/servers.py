"""Three MCP server processes (P0):

1. catalog-mcp   — catalog/pricing reads + pack conversions
2. inventory-mcp — inventory snapshots, consumption history, forecasts
3. ordering-mcp  — serviceability, quote reads, and the WRITE tool
                   create_approved_order (server-side revalidation)

Each runs as its own stdio subprocess. Identity comes from environment
variables set by the trusted launcher — tool arguments can never override
tenant or role.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from procurement.db.schema import (
    Approval, InventoryBatch, MenuDemand, Order, PurchaseHistory, Quote, Sku,
)
from procurement.mcp_servers.harness import (
    MCPCallContext, ToolDef, make_server, run_stdio,
)
from procurement.services.orders import OrderService, _aware
from procurement.services.replenishment import usable_stock


def _ctx_from_env() -> MCPCallContext:
    return MCPCallContext(
        tenant_id=os.environ.get("MCP_TENANT_ID", ""),
        actor_user_id=os.environ.get("MCP_ACTOR", ""),
        role=os.environ.get("MCP_ROLE", ""),
    )


def _session() -> Session:
    from procurement.db.schema import make_engine, make_session_factory
    engine = make_engine(os.environ.get("PROCUREMENT_DB_URL", "sqlite:///./procurement.db"))
    return make_session_factory(engine)()


# ---------------------------------------------------------------- catalog ----

def build_catalog_tools() -> list[ToolDef]:
    def search_catalog(query: str, limit: int = 10) -> dict:
        s = _session()
        try:
            skus = s.execute(select(Sku).where(Sku.active == True)).scalars().all()  # noqa: E712
            q = query.lower()
            hits = []
            for sku in skus:
                aliases = json.loads(sku.aliases_json)
                hay = " ".join([sku.name.lower()] + aliases + [sku.family])
                if q in hay:
                    hits.append({"sku_id": sku.sku_id, "name": sku.name,
                                 "family": sku.family, "pack_unit": sku.pack_unit,
                                 "pack_amount": sku.pack_amount})
            return {"results": hits[:limit], "count": len(hits)}
        finally:
            s.close()

    def get_sku(sku_id: str) -> dict:
        s = _session()
        try:
            sku = s.get(Sku, sku_id)
            if sku is None:
                return {"error": "not_found"}
            return {"sku_id": sku.sku_id, "name": sku.name, "family": sku.family,
                    "aliases": json.loads(sku.aliases_json), "base_unit": sku.base_unit,
                    "pack_unit": sku.pack_unit, "pack_amount": sku.pack_amount,
                    "price_paise_per_base": sku.price_paise_per_base,
                    "tax_rate_bp": sku.tax_rate_bp, "storage": sku.storage,
                    "snapshot_at": "live", "currency": "INR"}
        finally:
            s.close()

    return [
        ToolDef(name="search_catalog", description="Search active catalog by name/alias",
                schema={"type": "object", "properties": {"query": {"type": "string"},
                                                         "limit": {"type": "integer"}},
                        "required": ["query"]},
                handler=search_catalog),
        ToolDef(name="get_sku", description="Get one SKU with price snapshot",
                schema={"type": "object", "properties": {"sku_id": {"type": "string"}},
                        "required": ["sku_id"]},
                handler=get_sku),
    ]


# -------------------------------------------------------------- inventory ----

def build_inventory_tools() -> list[ToolDef]:
    def get_inventory_snapshot(outlet_id: str, sku_id: str | None = None) -> dict:
        ctx = _ctx_from_env()
        s = _session()
        try:
            if not outlet_id.startswith(ctx.tenant_id):
                # outlet scoping check: outlet must belong to the caller tenant
                from procurement.db.schema import Outlet
                outlet = s.get(Outlet, outlet_id)
                if outlet is None or outlet.tenant_id != ctx.tenant_id:
                    return {"error": "not_found", "reason": "cross_tenant_or_missing"}
            conds = [InventoryBatch.tenant_id == ctx.tenant_id,
                     InventoryBatch.outlet_id == outlet_id]
            if sku_id:
                conds.append(InventoryBatch.sku_id == sku_id)
            batches = s.execute(select(InventoryBatch).where(*conds)).scalars().all()
            return {"outlet_id": outlet_id, "asof_hint": "live",
                    "batches": [{"batch_id": b.batch_id, "sku_id": b.sku_id,
                                 "qty_base": b.qty_base, "reserved_base": b.reserved_base,
                                 "expires_at": b.expires_at, "expired_sim": b.expired_sim,
                                 "quality_hold": b.quality_hold} for b in batches]}
        finally:
            s.close()

    def get_consumption_history(outlet_id: str, days: int = 30) -> dict:
        ctx = _ctx_from_env()
        s = _session()
        try:
            from procurement.db.schema import Outlet
            outlet = s.get(Outlet, outlet_id)
            if outlet is None or outlet.tenant_id != ctx.tenant_id:
                return {"error": "not_found", "reason": "cross_tenant_or_missing"}
            rows = s.execute(
                select(MenuDemand).where(MenuDemand.outlet_id == outlet_id)
                .order_by(MenuDemand.date.desc()).limit(days * 20)
            ).scalars().all()
            return {"outlet_id": outlet_id,
                    "rows": [{"date": r.date, "menu_item": r.menu_item,
                              "sold": r.sold, "covers": r.covers,
                              "stockout_flag": r.stockout_flag} for r in rows]}
        finally:
            s.close()

    def get_outlet_profile(outlet_id: str) -> dict:
        ctx = _ctx_from_env()
        s = _session()
        try:
            from procurement.db.schema import Outlet
            outlet = s.get(Outlet, outlet_id)
            if outlet is None or outlet.tenant_id != ctx.tenant_id:
                return {"error": "not_found", "reason": "cross_tenant_or_missing"}
            return {"outlet_id": outlet.outlet_id, "name": outlet.name,
                    "city": outlet.city, "cuisine": outlet.cuisine,
                    "zone": outlet.zone, "warehouse_id": outlet.warehouse_id,
                    "timezone": "Asia/Kolkata"}
        finally:
            s.close()

    return [
        ToolDef(name="get_inventory_snapshot",
                description="Usable stock by batch (FEFO-eligible view)",
                schema={"type": "object",
                        "properties": {"outlet_id": {"type": "string"},
                                       "sku_id": {"type": "string"}},
                        "required": ["outlet_id"]},
                handler=get_inventory_snapshot),
        ToolDef(name="get_consumption_history",
                description="Per-day menu item sales with stockout censoring",
                schema={"type": "object",
                        "properties": {"outlet_id": {"type": "string"},
                                       "days": {"type": "integer"}},
                        "required": ["outlet_id"]},
                handler=get_consumption_history),
        ToolDef(name="get_outlet_profile", description="Outlet profile (scoped)",
                schema={"type": "object", "properties": {"outlet_id": {"type": "string"}},
                        "required": ["outlet_id"]},
                handler=get_outlet_profile),
    ]


# --------------------------------------------------------------- ordering ----

def build_ordering_tools() -> list[ToolDef]:
    def get_quote(quote_id: str) -> dict:
        ctx = _ctx_from_env()
        s = _session()
        try:
            quote = s.get(Quote, quote_id)
            if quote is None or quote.tenant_id != ctx.tenant_id:
                return {"error": "not_found", "reason": "cross_tenant_or_missing"}
            return {"quote_id": quote.quote_id, "status": quote.status,
                    "digest": quote.digest, "total_paise": quote.total_paise,
                    "lines": json.loads(quote.lines_json),
                    "expires_at": quote.expires_at.isoformat(),
                    "currency": "INR"}
        finally:
            s.close()

    def get_order_status(order_id: str) -> dict:
        ctx = _ctx_from_env()
        s = _session()
        try:
            order = s.get(Order, order_id)
            if order is None or order.tenant_id != ctx.tenant_id:
                return {"error": "not_found", "reason": "cross_tenant_or_missing"}
            return {"order_id": order.order_id, "status": order.status,
                    "total_paise": order.total_paise,
                    "delivery_date": order.delivery_date}
        finally:
            s.close()

    def create_approved_order(quote_id: str, quote_digest: str, approval_id: str,
                              idempotency_key: str) -> dict:
        """WRITE tool. Server-side revalidation: identity from env, digest from
        trusted storage, approval state checked independently. Returns stable
        business outcome; never partial success."""
        ctx = _ctx_from_env()
        s = _session()
        try:
            if ctx.role not in ("outlet_approver", "multi_outlet_approver",
                                "tenant_admin", "outlet_requester"):
                return {"outcome": "rejected", "reason": "role_not_authorized"}
            quote = s.get(Quote, quote_id)
            if quote is None or quote.tenant_id != ctx.tenant_id:
                return {"outcome": "rejected", "reason": "quote_not_found"}
            outlet_id = quote.outlet_id
            svc = OrderService(s)
            res = svc.execute_approved_order(
                tenant_id=ctx.tenant_id, outlet_id=outlet_id, quote_id=quote_id,
                quote_digest_claim=quote_digest, approval_id=approval_id,
                idempotency_key=idempotency_key, actor_user_id=ctx.actor_user_id,
            )
            return {"outcome": res.outcome, "reason": res.reason, "order": res.order}
        finally:
            s.close()

    def get_purchase_history(outlet_id: str, limit: int = 50) -> dict:
        ctx = _ctx_from_env()
        s = _session()
        try:
            from procurement.db.schema import Outlet
            outlet = s.get(Outlet, outlet_id)
            if outlet is None or outlet.tenant_id != ctx.tenant_id:
                return {"error": "not_found", "reason": "cross_tenant_or_missing"}
            rows = s.execute(
                select(PurchaseHistory).where(PurchaseHistory.outlet_id == outlet_id)
                .order_by(PurchaseHistory.date.desc()).limit(limit)
            ).scalars().all()
            return {"outlet_id": outlet_id,
                    "rows": [{"date": r.date, "sku_id": r.sku_id,
                              "qty_base": r.qty_base,
                              "unit_price_paise": r.unit_price_paise} for r in rows]}
        finally:
            s.close()

    return [
        ToolDef(name="get_quote", description="Read an exact quote (immutable lines)",
                schema={"type": "object", "properties": {"quote_id": {"type": "string"}},
                        "required": ["quote_id"]},
                handler=get_quote),
        ToolDef(name="get_order_status", description="Order status lookup",
                schema={"type": "object", "properties": {"order_id": {"type": "string"}},
                        "required": ["order_id"]},
                handler=get_order_status),
        ToolDef(name="get_purchase_history", description="Prior purchases for reorder",
                schema={"type": "object",
                        "properties": {"outlet_id": {"type": "string"},
                                       "limit": {"type": "integer"}},
                        "required": ["outlet_id"]},
                handler=get_purchase_history),
        ToolDef(name="create_approved_order",
                description="WRITE: execute an approved exact quote atomically. "
                            "Server revalidates digest, approval, stock and budget.",
                schema={"type": "object",
                        "properties": {"quote_id": {"type": "string"},
                                       "quote_digest": {"type": "string"},
                                       "approval_id": {"type": "string"},
                                       "idempotency_key": {"type": "string"}},
                        "required": ["quote_id", "quote_digest", "approval_id",
                                     "idempotency_key"]},
                handler=create_approved_order, writes=True, risk="high"),
    ]


SERVER_BUILDERS = {
    "catalog": build_catalog_tools,
    "inventory": build_inventory_tools,
    "ordering": build_ordering_tools,
}


def main() -> None:
    which = os.environ.get("MCP_SERVER_NAME", "") or (sys.argv[1] if len(sys.argv) > 1 else "catalog")
    tools = SERVER_BUILDERS[which]()
    srv = make_server(f"procurement-{which}-mcp", tools)
    asyncio.run(run_stdio(srv))


if __name__ == "__main__":
    main()
