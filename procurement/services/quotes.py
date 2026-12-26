"""Quote building and validation. Quotes are immutable once issued: lines are
frozen, canonically serialized and hashed. Any material change => new quote.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from procurement.db.schema import Quote, Sku
from procurement.domain.money import Money


def _aware(dt: datetime) -> datetime:
    """SQLite stores naive UTC datetimes; treat stored values as UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


@dataclass
class QuoteLine:
    sku_id: str
    name: str
    packs: int
    pack_unit: str
    pack_amount: int  # base units per pack
    base_qty: int     # packs * pack_amount
    unit_price_paise: int  # per base unit
    tax_rate_bp: int
    line_subtotal_paise: int
    line_tax_paise: int
    line_total_paise: int
    source: str  # "requested" | "recommended" | "substitution"
    evidence: dict


def canonical_quote_dict(quote_id: str, tenant_id: str, outlet_id: str,
                         lines: list[dict], subtotal: int, tax: int, fees: int,
                         total: int, currency: str, delivery_date: str) -> dict:
    return {
        "quote_id": quote_id,
        "tenant_id": tenant_id,
        "outlet_id": outlet_id,
        "lines": lines,
        "subtotal_paise": subtotal,
        "tax_paise": tax,
        "fees_paise": fees,
        "total_paise": total,
        "currency": currency,
        "delivery_date": delivery_date,
    }


def quote_digest(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


class QuoteService:
    QUOTE_TTL_MINUTES = 30

    def __init__(self, session: Session):
        self.session = session

    def build_lines(self, plan_lines: list[dict]) -> list[QuoteLine]:
        """plan_lines: [{sku_id, packs, source, evidence}] — prices from catalog."""
        out = []
        for pl in plan_lines:
            sku = self.session.get(Sku, pl["sku_id"])
            if sku is None:
                raise ValueError(f"unknown sku {pl['sku_id']}")
            base_qty = pl["packs"] * sku.pack_amount
            subtotal = base_qty * sku.price_paise_per_base
            tax = subtotal * sku.tax_rate_bp // 10000
            out.append(QuoteLine(
                sku_id=sku.sku_id, name=sku.name, packs=pl["packs"],
                pack_unit=sku.pack_unit, pack_amount=sku.pack_amount,
                base_qty=base_qty, unit_price_paise=sku.price_paise_per_base,
                tax_rate_bp=sku.tax_rate_bp, line_subtotal_paise=subtotal,
                line_tax_paise=tax, line_total_paise=subtotal + tax,
                source=pl.get("source", "recommended"),
                evidence=pl.get("evidence", {}),
            ))
        return out

    def issue_quote(self, *, tenant_id: str, outlet_id: str, workflow_id: str,
                    lines: list[QuoteLine], delivery_date: str,
                    fees_paise: int = 0) -> Quote:
        subtotal = sum(l.line_subtotal_paise for l in lines)
        tax = sum(l.line_tax_paise for l in lines)
        total = subtotal + tax + fees_paise
        quote_id = f"quote_{workflow_id}_{int(datetime.now(timezone.utc).timestamp())}"
        lines_json = json.dumps([l.__dict__ for l in lines], sort_keys=True)
        payload = canonical_quote_dict(
            quote_id, tenant_id, outlet_id, json.loads(lines_json),
            subtotal, tax, fees_paise, total, "INR", delivery_date,
        )
        digest = quote_digest(payload)
        quote = Quote(
            quote_id=quote_id, tenant_id=tenant_id, outlet_id=outlet_id,
            workflow_id=workflow_id, lines_json=lines_json,
            subtotal_paise=subtotal, tax_paise=tax, fees_paise=fees_paise,
            total_paise=total, digest=digest, delivery_date=delivery_date,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=self.QUOTE_TTL_MINUTES),
            status="ACTIVE",
        )
        self.session.add(quote)
        self.session.commit()
        return quote

    def validate_active(self, quote_id: str, *, tenant_id: str,
                        expected_digest: str | None = None) -> tuple[Quote | None, str]:
        """Returns (quote, error). error is '' when valid."""
        quote = self.session.get(Quote, quote_id)
        if quote is None:
            return None, "quote_not_found"
        if quote.tenant_id != tenant_id:
            return None, "quote_not_found"  # cross-tenant access == not found
        if quote.status != "ACTIVE":
            return None, f"quote_{quote.status.lower()}"
        if _aware(quote.expires_at) < datetime.now(timezone.utc):
            quote.status = "EXPIRED"
            self.session.commit()
            return None, "quote_expired"
        if expected_digest is not None and quote.digest != expected_digest:
            return None, "quote_digest_mismatch"
        return quote, ""

    def invalidate(self, quote_id: str, reason: str) -> None:
        quote = self.session.get(Quote, quote_id)
        if quote and quote.status == "ACTIVE":
            quote.status = f"INVALIDATED_{reason.upper()}"
            self.session.commit()

    def lines_of(self, quote: Quote) -> list[dict]:
        return json.loads(quote.lines_json)
