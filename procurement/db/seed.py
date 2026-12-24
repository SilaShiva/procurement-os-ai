"""Seed the database from the synthetic generator output."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from procurement.data.generator import build_dataset
from procurement.db.schema import (
    AuditEvent, BudgetLedger, InventoryBatch, MenuDemand, Order, Outlet,
    PurchaseHistory, Quote, Recipe, Sku, Tenant, User,
)


def seed_database(session: Session, data: dict | None = None) -> dict:
    data = data or build_dataset()
    counts = {"skus": 0, "tenants": 0, "outlets": 0, "users": 0,
              "demand": 0, "inventory": 0, "history": 0, "recipes": 0}

    for spec in data["catalog"]:
        session.add(Sku(
            sku_id=spec["sku_id"], name=spec["name"], family=spec["family"],
            category=spec["category"], aliases_json=json.dumps(spec["aliases"]),
            base_unit=spec["base_unit"], base_amount=spec["base_amount"],
            pack_unit=spec["pack_unit"], pack_amount=spec["pack_amount"],
            pack_content_json=json.dumps(spec.get("pack_content")),
            storage=spec["storage"], price_paise_per_base=spec["price_paise_per_base"],
            tax_rate_bp=spec["tax_rate_bp"], perishable_days=spec["perishable_days"],
            active=spec["active"],
        ))
        counts["skus"] += 1
    session.flush()  # skus before anything that references them

    for wh in data["warehouses"]:
        pass  # warehouses live in config, not a tenant-scoped table

    for tenant in data["tenants"]:
        session.add(Tenant(
            tenant_id=tenant["tenant_id"], name=tenant["name"],
            budget_paise_per_order=tenant["budget_paise_per_order"],
            approval_separation=tenant["approval_separation"],
        ))
        counts["tenants"] += 1
        session.flush()  # tenants before outlets/users
        for outlet in tenant["outlets"]:
            session.add(Outlet(
                outlet_id=outlet["outlet_id"], tenant_id=tenant["tenant_id"],
                name=outlet["name"], city=outlet["city"], cuisine=outlet["cuisine"],
                zone=outlet.get("zone", ""), warehouse_id=outlet.get("warehouse_id", "WH-BLR-SOUTH"),
            ))
            counts["outlets"] += 1
        for user in tenant["users"]:
            from procurement.db.schema import User as User_
            session.add(User_(
                user_id=user["user_id"], tenant_id=tenant["tenant_id"],
                name=user["name"], role=user["role"], outlet_id=user.get("outlet_id"),
                approval_limit_paise=user["approval_limit_paise"],
            ))
            counts["users"] += 1

        for row in tenant["menu_demand"]:
            session.add(MenuDemand(
                tenant_id=tenant["tenant_id"], outlet_id=row["outlet_id"],
                date=row["date"], menu_item=row["menu_item"], covers=row["covers"],
                sold=row["sold"], stockout_flag=row["stockout_flag"],
                event_flag=row["event_flag"],
            ))
            counts["demand"] += 1

        for row in tenant["inventory"]:
            session.add(InventoryBatch(
                batch_id=row["batch_id"], tenant_id=tenant["tenant_id"],
                outlet_id=row["outlet_id"], sku_id=row["sku_id"],
                qty_base=row["qty_base"], reserved_base=row["reserved_base"],
                received_at=row["received_at"], expires_at=row["expires_at"],
                quality_hold=row["quality_hold"], expired_sim=row["expired_sim"],
            ))
            counts["inventory"] += 1

        for row in tenant["purchase_history"]:
            session.add(PurchaseHistory(
                tenant_id=tenant["tenant_id"], outlet_id=row["outlet_id"],
                date=row["date"], sku_id=row["sku_id"], qty_base=row["qty_base"],
                unit_price_paise=row["unit_price_paise"],
            ))
            counts["history"] += 1

    # recipes: tenant-agnostic but stored per tenant for scoping
    for tenant in data["tenants"]:
        cuisine_items = set()
        for row in tenant["menu_demand"]:
            cuisine_items.add(row["menu_item"])
        for menu_item in sorted(cuisine_items):
            recipe = data["recipes"].get(menu_item, {})
            for family, qty in recipe.items():
                # Recipe quantities are per serving in display units:
                # g for mass ingredients, ml for volume, count for discrete
                # (egg/lemon). Convert to base units (g/ml/count = *1 for
                # count, *1000 for kg->g or l->ml display conventions).
                if family in ("egg", "lemon"):
                    gross = int(round(qty))          # count per serving
                else:
                    gross = int(round(qty))          # grams/ml per serving
                session.add(Recipe(
                    tenant_id=tenant["tenant_id"], menu_item=menu_item,
                    ingredient_family=family, gross_qty_base=gross, version=1,
                ))
                counts["recipes"] += 1

    session.commit()
    return counts


if __name__ == "__main__":
    import pathlib
    from procurement.db.schema import create_all, make_engine, make_session_factory
    db_path = pathlib.Path("./procurement.db")
    if db_path.exists():
        db_path.unlink()
    engine = make_engine("sqlite:///./procurement.db")
    create_all(engine)
    with make_session_factory(engine)() as s:
        counts = seed_database(s)
    print("seeded:", counts)
