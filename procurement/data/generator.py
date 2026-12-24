"""Deterministic synthetic data generator for ProcurementOS AI.

Generates two synthetic tenants (an independent restaurant and a multi-outlet
chain), a shared catalog with Hinglish/English aliases, recipes, tiered
prices, 180 days of per-outlet menu-item demand with weekday/weekend/event
patterns, inventory batches with expiries, purchase history and budgets.

Everything is seeded and reproducible. All data is synthetic; no real
customers, suppliers or prices are represented.
"""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))

SEED = 20261228
DAYS_HISTORY = 180
HISTORY_START = datetime(2026, 7, 2, tzinfo=IST)  # data ends 2026-12-28 (build date)

# ---------------------------------------------------------------- catalog ----

# (sku_id, name, family, category, aliases, base_unit, base_amount, pack_unit,
#  pack_amount, storage, price_per_base_paise, tax_rate_bp, perishable_days)
CATALOG_SPEC: list[dict] = [
    # -- vegetables (perishable) --
    dict(sku="SKU-ONION-RED", name="Onion Red Grade A", family="onion", category="vegetables",
         aliases=["pyaz", "onion", "red onion", "kanda"], base=("g", 1), pack=("kg", 5),
         storage="ambient", price_paise=4000, tax_bp=0, perishable_days=21),
    dict(sku="SKU-TOMATO-HYB", name="Tomato Hybrid", family="tomato", category="vegetables",
         aliases=["tamatar", "tomato", "tomatoes"], base=("g", 1), pack=("kg", 5),
         storage="ambient", price_paise=4000, tax_bp=0, perishable_days=7),
    dict(sku="SKU-POTATO-JY", name="Potato Jyoti", family="potato", category="vegetables",
         aliases=["aloo", "potato", "batata"], base=("g", 1), pack=("kg", 10),
         storage="ambient", price_paise=2800, tax_bp=0, perishable_days=30),
    dict(sku="SKU-GARLIC-PLD", name="Garlic Peeled", family="garlic", category="vegetables",
         aliases=["lasun", "lehsun", "garlic"], base=("g", 1), pack=("kg", 1),
         storage="cold", price_paise=18000, tax_bp=0, perishable_days=14),
    dict(sku="SKU-GINGER", name="Ginger Fresh", family="ginger", category="vegetables",
         aliases=["adrak", "ginger"], base=("g", 1), pack=("kg", 1),
         storage="cold", price_paise=12000, tax_bp=0, perishable_days=14),
    dict(sku="SKU-GREENCHILLI", name="Green Chilli", family="green_chilli", category="vegetables",
         aliases=["hari mirch", "green chilli", "mirchi"], base=("g", 1), pack=("kg", 2),
         storage="cold", price_paise=6000, tax_bp=0, perishable_days=7),
    dict(sku="SKU-CORIANDER", name="Coriander Bunch", family="coriander", category="vegetables",
         aliases=["dhania", "coriander", "kothmir"], base=("unit", 1), pack=("unit", 10),
         storage="cold", price_paise=1500, tax_bp=0, perishable_days=4),
    dict(sku="SKU-LEMON", name="Lemon", family="lemon", category="vegetables",
         aliases=["nimbu", "lemon", "limbu"], base=("unit", 1), pack=("unit", 50),
         storage="ambient", price_paise=400, tax_bp=0, perishable_days=14),
    # -- dairy --
    dict(sku="SKU-BUTTER-AMUL", name="Butter Pasteurised 500g (DairyOne)",
         family="butter", category="dairy", aliases=["butter", "makhan"],
         base=("g", 1), pack=("packet", 1), storage="cold", price_paise=52000,
         tax_bp=1200, perishable_days=60,
         pack_content=dict(unit="g", amount=500)),
    dict(sku="SKU-PANEER-FRESH", name="Paneer Fresh 1kg", family="paneer", category="dairy",
         aliases=["paneer", "cottage cheese"], base=("g", 1), pack=("packet", 1),
         storage="cold", price_paise=34000, tax_bp=500, perishable_days=6,
         pack_content=dict(unit="g", amount=1000)),
    dict(sku="SKU-CREAM-25", name="Fresh Cream 25% (1L Tetra)", family="cream", category="dairy",
         aliases=["cream", "malai", "fresh cream"], base=("ml", 1), pack=("l", 1),
         storage="cold", price_paise=18000, tax_bp=1200, perishable_days=30),
    dict(sku="SKU-CURD-BULK", name="Curd Bulk 5kg Pail", family="curd", category="dairy",
         aliases=["dahi", "curd", "yogurt"], base=("g", 1), pack=("kg", 5),
         storage="cold", price_paise=15000, tax_bp=500, perishable_days=5),
    # -- staples / grains --
    dict(sku="SKU-RICE-SONA", name="Sona Masoori Rice 25kg Bag (GrainField)",
         family="rice", category="staples", aliases=["rice", "chawal", "sona masoori"],
         base=("g", 1), pack=("bag", 1), storage="ambient", price_paise=240000,
         tax_bp=500, perishable_days=365,
         pack_content=dict(unit="g", amount=25000)),
    dict(sku="SKU-RICE-BASMATI", name="Basmati Rice Classic 10kg (GrainField)",
         family="rice", category="staples", aliases=["basmati", "basmati rice", "basmati chawal"],
         base=("g", 1), pack=("bag", 1), storage="ambient", price_paise=160000,
         tax_bp=500, perishable_days=365,
         pack_content=dict(unit="g", amount=10000)),
    dict(sku="SKU-ATTA-CHAKKI", name="Whole Wheat Atta 10kg (GrainField)",
         family="atta", category="staples", aliases=["atta", "flour", "gehu atta"],
         base=("g", 1), pack=("bag", 1), storage="ambient", price_paise=45000,
         tax_bp=0, perishable_days=180,
         pack_content=dict(unit="g", amount=10000)),
    dict(sku="SKU-OIL-SUNFLOWER", name="Sunflower Oil 15L Tin (GoldenDrop)",
         family="oil", category="staples", aliases=["oil", "tel", "cooking oil", "sunflower oil"],
         base=("ml", 1), pack=("tin", 1), storage="ambient", price_paise=210000,
         tax_bp=500, perishable_days=540,
         pack_content=dict(unit="l", amount=15)),
    dict(sku="SKU-OIL-GROUNDNUT", name="Groundnut Oil 15L Tin (GoldenDrop)",
         family="oil", category="staples", aliases=["groundnut oil", "mungfali tel"],
         base=("ml", 1), pack=("tin", 1), storage="ambient", price_paise=255000,
         tax_bp=500, perishable_days=540,
         pack_content=dict(unit="l", amount=15)),
    dict(sku="SKU-SALT-IOD", name="Iodised Salt 1kg", family="salt", category="staples",
         aliases=["namak", "salt"], base=("g", 1), pack=("packet", 1),
         storage="ambient", price_paise=2800, tax_bp=0, perishable_days=730,
         pack_content=dict(unit="g", amount=1000)),
    dict(sku="SKU-SUGAR-REF", name="Refined Sugar 5kg", family="sugar", category="staples",
         aliases=["cheeni", "sugar", "sakkhar"], base=("g", 1), pack=("kg", 5),
         storage="ambient", price_paise=24000, tax_bp=500, perishable_days=730),
    # -- spices (non-perishable) --
    dict(sku="SKU-TURMERIC-500", name="Turmeric Powder 500g", family="turmeric",
         category="spices", aliases=["haldi", "turmeric"], base=("g", 1), pack=("packet", 1),
         storage="ambient", price_paise=14000, tax_bp=500, perishable_days=540,
         pack_content=dict(unit="g", amount=500)),
    dict(sku="SKU-CHILLI-PWD", name="Red Chilli Powder 500g", family="chilli_powder",
         category="spices", aliases=["lal mirch powder", "chilli powder"],
         base=("g", 1), pack=("packet", 1), storage="ambient", price_paise=21000,
         tax_bp=500, perishable_days=540,
         pack_content=dict(unit="g", amount=500)),
    dict(sku="SKU-GARAM-MASALA", name="Garam Masala 500g", family="garam_masala",
         category="spices", aliases=["garam masala", "masala"], base=("g", 1),
         pack=("packet", 1), storage="ambient", price_paise=32000, tax_bp=500,
         perishable_days=540,
         pack_content=dict(unit="g", amount=500)),
    # -- protein --
    dict(sku="SKU-CHICKEN-BONELESS", name="Chicken Boneless Frozen 1kg",
         family="chicken", category="protein", aliases=["chicken", "boneless chicken", "murgh"],
         base=("g", 1), pack=("kg", 1), storage="frozen", price_paise=32000,
         tax_bp=0, perishable_days=180),
    dict(sku="SKU-EGG-TRAY", name="Table Eggs Tray of 30", family="egg", category="protein",
         aliases=["anda", "eggs", "egg"], base=("unit", 1), pack=("tray", 1),
         storage="cold", price_paise=24000, tax_bp=0, perishable_days=21,
         pack_content=dict(unit="unit", amount=30)),
    dict(sku="SKU-PANEER-SUB", name="Paneer Malai Premium 1kg (DairyOne)",
         family="paneer", category="dairy", aliases=["malai paneer", "premium paneer"],
         base=("g", 1), pack=("packet", 1), storage="cold", price_paise=42000,
         tax_bp=500, perishable_days=6,
         pack_content=dict(unit="g", amount=1000)),
    # -- packaging --
    dict(sku="SKU-BOX-750ML", name="Kraft Takeaway Box 750ml (50pc)",
         family="packaging_box", category="packaging", aliases=["box", "packing box",
         "takeaway box"], base=("unit", 1), pack=("case", 1), storage="ambient",
         price_paise=60000, tax_bp=1800, perishable_days=3650,
         pack_content=dict(unit="unit", amount=50)),
    dict(sku="SKU-BAG-PAPER", name="Paper Carry Bag Medium (100pc)",
         family="packaging_bag", category="packaging", aliases=["paper bag", "carry bag"],
         base=("unit", 1), pack=("case", 1), storage="ambient", price_paise=35000,
         tax_bp=1800, perishable_days=3650,
         pack_content=dict(unit="unit", amount=100)),
]

# Approved substitution families: buyer may accept any SKU within family.
SUBSTITUTION_FAMILIES: dict[str, list[str]] = {
    "rice": ["SKU-RICE-SONA", "SKU-RICE-BASMATI"],
    "oil": ["SKU-OIL-SUNFLOWER", "SKU-OIL-GROUNDNUT"],
    "paneer": ["SKU-PANEER-FRESH", "SKU-PANEER-SUB"],
}

# ---------------------------------------------------------------- recipes ----

# menu item -> ingredient family usage per serving (gross grams/ml/count)
RECIPES: dict[str, dict[str, float]] = {
    "butter_chicken": {"chicken": 180, "butter": 25, "tomato": 120, "onion": 60,
                       "cream": 30, "garam_masala": 4, "garlic": 8, "ginger": 8},
    "paneer_butter_masala": {"paneer": 150, "butter": 20, "tomato": 100, "onion": 50,
                             "cream": 30, "garam_masala": 3, "garlic": 5, "ginger": 5},
    "dal_tadka": {"rice": 120, "turmeric": 2, "garlic": 4, "garam_masala": 2},
    "veg_biryani": {"rice": 200, "onion": 80, "potato": 60, "green_chilli": 5,
                    "garlic": 6, "ginger": 6, "garam_masala": 4},
    "chicken_biryani": {"rice": 200, "chicken": 160, "onion": 90, "green_chilli": 5,
                        "garlic": 8, "ginger": 8, "garam_masala": 5},
    "roti": {"atta": 55},
    "jeera_aloo": {"potato": 150, "green_chilli": 3, "turmeric": 1},
    "masala_dosa": {"rice": 90, "potato": 80, "onion": 40, "green_chilli": 2},
    "lemon_rice": {"rice": 150, "lemon": 0.4, "green_chilli": 2},
    "egg_curry": {"egg": 1.2, "onion": 60, "tomato": 70, "garam_masala": 3},
}

# --------------------------------------------------------------- tenants ----

@dataclass
class TenantSpec:
    tenant_id: str
    name: str
    outlets: list[dict]
    users: list[dict]
    budget_paise_per_order: int
    menu: dict[str, float]  # menu item -> share of covers
    daily_covers: tuple[int, int]  # range
    approval_separation: bool


TENANT_A = TenantSpec(
    tenant_id="tenant_a",
    name="Spice Route Kitchen",
    outlets=[dict(outlet_id="outlet_a1", name="Spice Route Koramangala",
                  city="Bengaluru", cuisine="north_indian",
                  zone="south_bengaluru", warehouse="WH-BLR-SOUTH")],
    users=[
        dict(user_id="user_ravi_owner", name="Ravi Menon", role="outlet_approver",
             outlet_id="outlet_a1", approval_limit_paise=2_500_000),
        dict(user_id="user_priya_mgr", name="Priya Das", role="outlet_requester",
             outlet_id="outlet_a1", approval_limit_paise=0),
    ],
    budget_paise_per_order=2_500_000,  # ₹25,000
    menu={"butter_chicken": 0.28, "paneer_butter_masala": 0.22, "dal_tadka": 0.18,
          "chicken_biryani": 0.14, "roti": 0.18},
    daily_covers=(120, 320),
    approval_separation=False,
)

TENANT_B = TenantSpec(
    tenant_id="tenant_b",
    name="Dosa Junction Foods",
    outlets=[dict(outlet_id="outlet_b1", name="Dosa Junction HSR",
                  city="Bengaluru", cuisine="south_indian",
                  zone="south_east_bengaluru", warehouse="WH-BLR-SOUTH"),
             dict(outlet_id="outlet_b2", name="Dosa Junction Indiranagar",
                  city="Bengaluru", cuisine="south_indian",
                  zone="east_bengaluru", warehouse="WH-BLR-EAST")],
    users=[
        dict(user_id="user_kiran_mgr", name="Kiran Shetty", role="outlet_requester",
             outlet_id="outlet_b1", approval_limit_paise=0),
        dict(user_id="user_meera_appr", name="Meera Iyer", role="multi_outlet_approver",
             outlet_id="outlet_b1", approval_limit_paise=4_000_000),
        dict(user_id="user_sanjay_req", name="Sanjay Rao", role="outlet_requester",
             outlet_id="outlet_b2", approval_limit_paise=0),
    ],
    budget_paise_per_order=4_000_000,
    menu={"masala_dosa": 0.42, "lemon_rice": 0.20, "jeera_aloo": 0.16,
          "egg_curry": 0.12, "roti": 0.10},
    daily_covers=(200, 450),
    approval_separation=True,
)

WAREHOUSES = [
    dict(warehouse_id="WH-BLR-SOUTH", city="Bengaluru", zone="south_bengaluru",
         lead_time_days=1, cutoff_ist="18:00", min_order_paise=100_000,
         delivery_fee_paise=4900, capacity_units=100_000),
    dict(warehouse_id="WH-BLR-EAST", city="Bengaluru", zone="east_bengaluru",
         lead_time_days=1, cutoff_ist="16:00", min_order_paise=100_000,
         delivery_fee_paise=4900, capacity_units=60_000),
]

# Events that spiked demand (footfall events near outlets)
EVENT_DAYS = {  # day offset from HISTORY_START -> multiplier
    45: 1.8, 46: 1.9, 47: 1.6,   # tech conference
    100: 2.1, 101: 2.2,          # stadium concert
    160: 1.7, 161: 1.8,          # wedding season weekend
}


def _hash01(*parts: str) -> float:
    """Deterministic uniform [0,1) from a string key."""
    h = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(h[:8], "big") / 2**64


class DataGenerator:
    """Builds the full synthetic dataset. Same seed => byte-identical output."""

    def __init__(self, seed: int = SEED, days: int = DAYS_HISTORY,
                 generated_at: datetime | None = None):
        self.seed = seed
        self.rng = random.Random(seed)
        self.days = days
        self._generated_at = generated_at  # None => omit from output (determinism)
        self._family_to_skus: dict[str, list[dict]] = {}
        for spec in CATALOG_SPEC:
            self._family_to_skus.setdefault(spec["family"], []).append(spec)

    # -- catalog ------------------------------------------------------------
    def catalog(self) -> list[dict]:
        rows = []
        for spec in CATALOG_SPEC:
            base_unit, base_amount = spec["base"]
            pack_unit, pack_amount = spec["pack"]
            # price_paise in CATALOG_SPEC is quoted per base_unit *display*
            # (paise per kg for mass, per litre for volume, per unit for
            # count). Convert to paise per BASE unit (per g / per ml / per
            # count) so every downstream calculation is unit-correct.
            per_base = spec["price_paise"]
            if base_unit == "g" and spec["pack"][0] in ("kg", "g"):
                # price quoted per kg unless the pack is already in g
                if spec["pack"][0] == "kg":
                    per_base = spec["price_paise"] // 1000
                else:
                    per_base = spec["price_paise"]  # per-g quote
            elif base_unit == "ml" and spec["pack"][0] == "l":
                per_base = spec["price_paise"] // 1000
            row = {
                "sku_id": spec["sku"],
                "name": spec["name"],
                "family": spec["family"],
                "category": spec["category"],
                "aliases": spec["aliases"],
                "base_unit": base_unit,
                "base_amount": base_amount,
                "pack_unit": pack_unit,
                "pack_amount": pack_amount,
                "pack_content": spec.get("pack_content"),
                "storage": spec["storage"],
                "price_paise_per_base": per_base,
                "tax_rate_bp": spec["tax_bp"],
                "perishable_days": spec["perishable_days"],
                "active": True,
            }
            rows.append(row)
        return rows

    def pack_conversion(self, spec: dict) -> dict:
        pc = spec.get("pack_content")
        if pc:
            return {"from_unit": spec["pack"][0], "from_amount": 1,
                    "to_unit": pc["unit"], "to_amount": pc["amount"]}
        return {"from_unit": spec["pack"][0], "from_amount": 1,
                "to_unit": spec["base"][0], "to_amount": spec["pack"][1]}

    # -- demand -------------------------------------------------------------
    def menu_demand(self, outlet_id: str, cuisine: str, covers_range: tuple[int, int],
                    menu: dict[str, float]) -> list[dict]:
        rows = []
        for day in range(self.days):
            date = HISTORY_START + timedelta(days=day)
            dow = date.weekday()
            base_low, base_high = covers_range
            weekend_factor = 1.25 if dow >= 5 else 1.0
            event_factor = EVENT_DAYS.get(day, 1.0)
            noise = 0.85 + 0.3 * _hash01(outlet_id, day, "covers")
            covers = int((base_low + (base_high - base_low) * _hash01(outlet_id, day))
                         * weekend_factor * event_factor * noise)
            for menu_item, share in menu.items():
                item_noise = 0.8 + 0.4 * _hash01(outlet_id, menu_item, day)
                # stockout censoring: some days demand was suppressed
                stockout = _hash01(outlet_id, menu_item, day, "so") < 0.04
                sold = int(covers * share * item_noise * (0.6 if stockout else 1.0))
                rows.append({
                    "date": date.date().isoformat(),
                    "outlet_id": outlet_id,
                    "menu_item": menu_item,
                    "covers": covers,
                    "sold": sold,
                    "stockout_flag": stockout,
                    "event_flag": event_factor > 1.0,
                })
        return rows

    # -- inventory ----------------------------------------------------------
    def inventory_batches(self, outlet_id: str) -> list[dict]:
        rows = []
        now = HISTORY_START + timedelta(days=self.days - 1)
        for spec in CATALOG_SPEC:
            n_batches = 2 if _hash01(outlet_id, spec["sku"], "nb") < 0.5 else 1
            for b in range(n_batches):
                pack_size_g = self._pack_base_amount(spec)
                # realistic stock: cheap staples stock deep, proteins moderate;
                # quantities are in packs so perishables stay plausible
                tier = 12 if spec["price_paise"] < 5000 else 8
                qty = int(pack_size_g * (4 + int(tier * _hash01(outlet_id, spec["sku"], b))))
                expiry_days = spec["perishable_days"]
                received = now - timedelta(days=int(6 * _hash01(outlet_id, spec["sku"], b, "r")))
                expires = received + timedelta(days=expiry_days)
                expired = expires < now and _hash01(spec["sku"], b, "exp") < 0.15
                rows.append({
                    "outlet_id": outlet_id,
                    "sku_id": spec["sku"],
                    "batch_id": f"{outlet_id}-{spec['sku']}-B{b}",
                    "qty_base": qty,
                    "reserved_base": 0,
                    "received_at": received.isoformat(),
                    "expires_at": expires.isoformat(),
                    "quality_hold": False,
                    "expired_sim": expired,
                })
        return rows

    def _pack_base_amount(self, spec: dict) -> int:
        pc = spec.get("pack_content")
        if pc:
            unit_factor = {"g": 1, "ml": 1, "unit": 1, "l": 1000, "kg": 1000}[pc["unit"]]
            return int(pc["amount"] * unit_factor)
        pack_unit, pack_amount = spec["pack"]
        base_unit = spec["base"][0]
        # pack unit may differ from base unit (pack='kg', base='g')
        if pack_unit == "kg" and base_unit == "g":
            return int(pack_amount * 1000)
        if pack_unit == "l" and base_unit == "ml":
            return int(pack_amount * 1000)
        return int(pack_amount * spec["base"][1])

    # -- purchase history ---------------------------------------------------
    def purchase_history(self, outlet_id: str) -> list[dict]:
        rows = []
        for day in range(0, self.days, 3):  # every ~3 days
            date = HISTORY_START + timedelta(days=day)
            n_lines = 2 + int(3 * _hash01(outlet_id, day, "lines"))
            for li in range(n_lines):
                spec = CATALOG_SPEC[int(_hash01(outlet_id, day, li) * len(CATALOG_SPEC)) % len(CATALOG_SPEC)]
                packs = 1 + int(3 * _hash01(outlet_id, day, li, "q"))
                pack_base = self._pack_base_amount(spec)
                rows.append({
                    "date": date.date().isoformat(),
                    "outlet_id": outlet_id,
                    "sku_id": spec["sku"],
                    "qty_base": packs * pack_base,
                    "unit_price_paise": spec["price_paise"],
                })
        return rows

    # -- full build ----------------------------------------------------------
    def build(self) -> dict:
        data: dict = {
            "seed": self.seed,
            **({"generated_at": datetime.now(IST).isoformat()} if self._generated_at else {}),
            "history_start": HISTORY_START.date().isoformat(),
            "history_end": (HISTORY_START + timedelta(days=self.days - 1)).date().isoformat(),
            "tenants": [],
            "catalog": self.catalog(),
            "warehouses": WAREHOUSES,
            "substitution_families": SUBSTITUTION_FAMILIES,
            "recipes": RECIPES,
        }
        for spec in (TENANT_A, TENANT_B):
            tenant = {
                "tenant_id": spec.tenant_id,
                "name": spec.name,
                "budget_paise_per_order": spec.budget_paise_per_order,
                "approval_separation": spec.approval_separation,
                "outlets": [],
                "users": [],
                "menu_demand": [],
                "inventory": [],
                "purchase_history": [],
            }
            for outlet in spec.outlets:
                tenant["outlets"].append(outlet)
                tenant["menu_demand"].extend(
                    self.menu_demand(outlet["outlet_id"], outlet["cuisine"],
                                     spec.daily_covers, spec.menu)
                )
                tenant["inventory"].extend(self.inventory_batches(outlet["outlet_id"]))
                tenant["purchase_history"].extend(
                    self.purchase_history(outlet["outlet_id"])
                )
            tenant["users"] = spec.users
            data["tenants"].append(tenant)
        return data


def build_dataset(seed: int = SEED, days: int = DAYS_HISTORY) -> dict:
    return DataGenerator(seed, days).build()


def write_dataset(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")


if __name__ == "__main__":
    d = build_dataset()
    n_dem = sum(len(t["menu_demand"]) for t in d["tenants"])
    n_inv = sum(len(t["inventory"]) for t in d["tenants"])
    n_ph = sum(len(t["purchase_history"]) for t in d["tenants"])
    print(f"tenants={len(d['tenants'])} skus={len(d['catalog'])} "
          f"demand_rows={n_dem} inventory_batches={n_inv} purchase_rows={n_ph}")
