"""Replenishment calculation: deterministic demand-to-net-requirement math.

Golden rule: net_requirement = max(0, expected_demand + safety_buffer
                                      - usable_on_hand - eligible_inbound)
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from procurement.db.schema import InventoryBatch


@dataclass
class ReplenishmentItem:
    sku_id: str
    family: str
    expected_demand_base: int
    safety_buffer_base: int
    usable_on_hand_base: int
    confirmed_inbound_base: int
    net_requirement_base: int
    pack_unit: str
    pack_amount_base: int
    packs_recommended: int
    rounding_surplus_base: int
    stale_inventory: bool


def usable_stock(session: Session, tenant_id: str, outlet_id: str,
                 sku_id: str, *, asof_iso: str) -> tuple[int, bool]:
    """FEFO-eligible usable stock: excludes expired and quality-held batches.
    Returns (usable_base, has_stale_data)."""
    batches = session.execute(
        select(InventoryBatch).where(
            InventoryBatch.tenant_id == tenant_id,
            InventoryBatch.outlet_id == outlet_id,
            InventoryBatch.sku_id == sku_id,
        )
    ).scalars().all()
    usable = 0
    stale = False
    for b in batches:
        if b.quality_hold:
            stale = True
            continue
        if b.expired_sim or b.expires_at <= asof_iso:
            continue
        if not b.last_observed_at:
            stale = True
        usable += max(0, b.qty_base - b.reserved_base)
    return usable, stale


def compute_replenishment(
    *, sku_id: str, family: str, expected_demand_base: int,
    safety_buffer_base: int, usable_on_hand_base: int,
    confirmed_inbound_base: int, pack_unit: str, pack_amount_base: int,
    stale_inventory: bool = False,
) -> ReplenishmentItem:
    net = max(0, expected_demand_base + safety_buffer_base
              - usable_on_hand_base - confirmed_inbound_base)
    if net == 0:
        packs = 0
    else:
        packs = -(-net // pack_amount_base)  # ceil division
    surplus = packs * pack_amount_base - net
    return ReplenishmentItem(
        sku_id=sku_id, family=family, expected_demand_base=expected_demand_base,
        safety_buffer_base=safety_buffer_base, usable_on_hand_base=usable_on_hand_base,
        confirmed_inbound_base=confirmed_inbound_base, net_requirement_base=net,
        pack_unit=pack_unit, pack_amount_base=pack_amount_base,
        packs_recommended=packs, rounding_surplus_base=surplus,
        stale_inventory=stale_inventory,
    )


def golden_fixture() -> ReplenishmentItem:
    """The deterministic fixture from the spec:
    demand 21kg, usable 5kg, inbound 0, buffer 3kg, pack 5kg.
    net = 19kg -> 4 packs = 20kg, surplus 1kg."""
    return compute_replenishment(
        sku_id="SKU-TOMATO-HYB", family="tomato",
        expected_demand_base=21_000, safety_buffer_base=3_000,
        usable_on_hand_base=5_000, confirmed_inbound_base=0,
        pack_unit="kg", pack_amount_base=5_000,
    )
