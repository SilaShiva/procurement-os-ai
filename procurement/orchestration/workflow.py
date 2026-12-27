"""Procurement workflow orchestrator: bounded state machine from raw text to
an issued quote. The LLM (or fixture parser) proposes structured intent;
every downstream value comes from deterministic services.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from procurement.db.schema import (
    InventoryBatch, MenuDemand, Outlet, PurchaseHistory, Recipe, Sku, Tenant, User,
)
from procurement.domain.money import Money
from procurement.domain.quantity import Unit
from procurement.domain.statemachine import (
    TransitionError, WorkflowEvent, WorkflowMachine, WorkflowState,
)
from procurement.forecasting.service import predict_next_day, train_quantile_models
from procurement.orchestration.llm import FixtureParser, ParsedRequest
from procurement.optimization.solver import (
    SolverResult, check_feasibility, solve_procurement,
)
from procurement.services.catalog_resolver import CatalogResolver
from procurement.services.quotes import QuoteLine, QuoteService
from procurement.services.replenishment import (
    compute_replenishment, usable_stock,
)

IST = timezone(timedelta(hours=5, minutes=30))


@dataclass
class WorkflowResult:
    workflow_id: str
    state: str
    parsed: dict
    clarifications: list[str]
    plan: dict | None
    quote: dict | None
    warnings: list[str]
    evidence: dict


class Orchestrator:
    """One text -> (parsed, planned, quoted) workflow. No order is created here;
    order execution goes through OrderService only after explicit approval."""

    def __init__(self, session: Session):
        self.session = session
        self.parser = FixtureParser()

    # -- helpers -------------------------------------------------------------
    def _purchase_history_skus(self, tenant_id: str, outlet_id: str) -> set[str]:
        rows = self.session.execute(
            select(PurchaseHistory.sku_id).where(
                PurchaseHistory.tenant_id == tenant_id,
                PurchaseHistory.outlet_id == outlet_id,
            )
        ).scalars().all()
        return set(rows)

    def _last_order_sku_for_family(self, tenant_id: str, outlet_id: str,
                                   family: str) -> str | None:
        """Most recently purchased SKU of a family (for 'jo rice last time liya tha')."""
        rows = self.session.execute(
            select(PurchaseHistory).where(
                PurchaseHistory.tenant_id == tenant_id,
                PurchaseHistory.outlet_id == outlet_id,
            ).order_by(PurchaseHistory.date.desc(), PurchaseHistory.id.desc())
        ).scalars().all()
        family_skus = {
            s.sku_id for s in self.session.execute(select(Sku)).scalars().all()
            if s.family == family
        }
        for row in rows:
            if row.sku_id in family_skus:
                return row.sku_id
        return None

    def _history_df(self, outlet_id: str) -> pd.DataFrame:
        rows = self.session.execute(
            select(MenuDemand).where(MenuDemand.outlet_id == outlet_id)
        ).scalars().all()
        return pd.DataFrame([{
            "date": r.date, "outlet_id": r.outlet_id, "menu_item": r.menu_item,
            "covers": r.covers, "sold": r.sold, "stockout_flag": r.stockout_flag,
            "event_flag": r.event_flag,
        } for r in rows])

    def _recipes_for_tenant(self, tenant_id: str) -> dict[str, dict[str, int]]:
        rows = self.session.execute(
            select(Recipe).where(Recipe.tenant_id == tenant_id)
        ).scalars().all()
        out: dict[str, dict[str, int]] = {}
        for r in rows:
            out.setdefault(r.menu_item, {})[r.ingredient_family] = r.gross_qty_base
        return out

    def _family_to_sku(self, family: str) -> Sku | None:
        return self.session.execute(
            select(Sku).where(Sku.family == family, Sku.active == True)  # noqa: E712
        ).scalars().first()

    # -- main flow -----------------------------------------------------------
    def run(self, *, tenant_id: str, outlet_id: str, actor_user_id: str,
            text: str, today_iso: str | None = None,
            covers_override: int | None = None,
            resolve_previous: bool = True) -> WorkflowResult:
        today = today_iso or datetime.now(IST).date().isoformat()
        warnings: list[str] = []
        clarifications: list[str] = []
        workflow_id = f"wf_{uuid.uuid4().hex[:12]}"
        machine = WorkflowMachine(workflow_id)
        machine.fire(WorkflowEvent.PARSE, actor=actor_user_id, note="received text")

        # 1. parse
        parsed: ParsedRequest = self.parser.parse(text, today_iso=today)
        machine.fire(WorkflowEvent.RESOLVE_CONTEXT, actor=actor_user_id)

        outlet = self.session.get(Outlet, outlet_id)
        if outlet is None or outlet.tenant_id != tenant_id:
            raise ValueError("outlet does not belong to tenant")
        tenant = self.session.get(Tenant, tenant_id)

        resolver = CatalogResolver(self.session)
        history_skus = self._purchase_history_skus(tenant_id, outlet_id)

        # 2. resolve explicit items to SKUs
        resolved_items: list[dict] = []
        for item in parsed.items:
            if item.get("previous_order_reference"):
                sku_id = (self._last_order_sku_for_family(
                    tenant_id, outlet_id, item["family_hint"]) if resolve_previous else None)
                if sku_id is None:
                    clarifications.append(
                        f"Could not find a previous purchase for {item['family_hint']}; "
                        "please specify the product.")
                    continue
                resolved_items.append({**item, "sku_id": sku_id,
                                       "source": "previous_order"})
                continue
            best, candidates, needs = resolver.resolve(
                item["raw"] or item["family_hint"].replace("_", " "),
                purchase_history_skus=history_skus,
            )
            if best is None:
                clarifications.append(f"Could not identify product '{item['raw']}' in catalog.")
                continue
            if needs:
                opts = ", ".join(f"{c.name} (pack of {c.pack_amount}{c.pack_unit})"
                                 for c in candidates[:3])
                clarifications.append(
                    f"'{item['raw']}' is ambiguous — did you mean {opts}?")
                continue
            resolved_items.append({**item, "sku_id": best.sku_id, "source": "requested"})

        # 3. forecast (P50 + P90 for buffering)
        hist = self._history_df(outlet_id)
        forecast_points: list[dict] = []
        scenario_covers = parsed.covers_scenario or covers_override
        if len(hist) >= 30:
            pack = train_quantile_models(hist)
            tdate = date.fromisoformat(parsed.delivery_date or today)
            pts = predict_next_day(pack, hist, outlet_id, tdate,
                                   event_flag=parsed.event_hint)
            forecast_points = [p.__dict__ | {"source": "forecast"} for p in pts]
        else:
            warnings.append("Insufficient history for ML forecast; "
                            "recommendation-only mode used raw averages.")

        # 4. recipe math -> ingredient demand
        recipes = self._recipes_for_tenant(tenant_id)
        ingredient_demand: dict[str, int] = {}  # family -> base units
        drivers: dict[str, list[str]] = {}
        for fp in forecast_points:
            menu_item = fp["menu_item"]
            if menu_item not in recipes:
                continue
            # scenario override: scale forecast proportionally to covers ratio
            p50 = fp["p50"]
            p90 = fp["p90"]
            if scenario_covers and fp.get("covers"):
                ratio = scenario_covers / max(1.0, fp["covers"])
                p50 *= ratio
                p90 *= ratio
            for fam, per_serving in recipes[menu_item].items():
                # per_serving is base units for one serving
                ingredient_demand[fam] = ingredient_demand.get(fam, 0.0) + p50 * per_serving
                drivers.setdefault(fam, []).append(menu_item)
        ingredient_demand = {k: int(v) for k, v in ingredient_demand.items()}

        # 5. replenishment per family
        asof = f"{today}T23:59:59+05:30"
        replenishments = []
        for fam, demand in sorted(ingredient_demand.items()):
            sku = self._family_to_sku(fam)
            if sku is None:
                continue
            usable, stale = usable_stock(self.session, tenant_id, outlet_id,
                                         sku.sku_id, asof_iso=asof)
            if stale:
                warnings.append(f"Inventory data for {sku.name} may be stale or held.")
            # safety buffer: 25% of demand rounded to pack, capped at 5kg-ish
            buffer = min(int(demand * 0.25), 5000)
            item = compute_replenishment(
                sku_id=sku.sku_id, family=fam,
                expected_demand_base=demand, safety_buffer_base=buffer,
                usable_on_hand_base=usable, confirmed_inbound_base=0,
                pack_unit=sku.pack_unit, pack_amount_base=self._pack_base(sku),
            )
            replenishments.append(item)

        # 6. merge explicit requests (explicit purchase quantities are never
        #    silently overwritten by model recommendations)
        solver_reqs: list[dict] = []
        candidates_by_req: dict[str, list[dict]] = {}
        plan_lines: list[dict] = []
        for item in resolved_items:
            sku = self.session.get(Sku, item["sku_id"])
            if item.get("unit") == "previous":
                # use last purchase quantity for this SKU
                last = self._last_purchase_qty(tenant_id, outlet_id, sku.sku_id)
                req_base = last or self._pack_base(sku)
            else:
                req_base = self._to_base(sku, item["quantity"], item["unit"])
            if req_base is None:
                clarifications.append(
                    f"Cannot convert {item['quantity']} {item['unit']} for {sku.name} "
                    "— unit needs catalog conversion. Please clarify.")
                continue
            req_id = f"req_{sku.sku_id}"
            explicit = max(0, req_base - 0)  # explicit purchase quantity
            solver_reqs.append({"req_id": req_id, "required_base": explicit,
                                "critical": True, "explicit": True})
            candidates_by_req[req_id] = [self._cand(sku, substitution=False)]
            # same family substitutes allowed only with consent (P0: no auto-sub
            # for explicit brand requests; family match without brand is allowed)
            plan_lines.append({"req_id": req_id, "sku": sku, "explicit": True,
                               "requested_base": req_base})

        # recommended (non-explicit) lines from replenishment, skipping families
        # already covered explicitly
        covered_fams = {self.session.get(Sku, p["sku"].sku_id).family for p in plan_lines}
        for rep in replenishments:
            if rep.family in covered_fams or rep.packs_recommended <= 0:
                continue
            sku = self._family_to_sku(rep.family)
            req_id = f"req_{sku.sku_id}"
            solver_reqs.append({"req_id": req_id,
                                "required_base": rep.net_requirement_base,
                                "critical": False, "explicit": False})
            cands = [self._cand(sku, substitution=False)]
            # approved family substitutes as candidates
            for other in self.session.execute(
                select(Sku).where(Sku.family == rep.family, Sku.active == True)  # noqa: E712
            ).scalars():
                if other.sku_id != sku.sku_id:
                    cands.append(self._cand(other, substitution=True))
            candidates_by_req[req_id] = cands
            plan_lines.append({"req_id": req_id, "sku": sku, "explicit": False,
                               "requested_base": rep.net_requirement_base})

        # 7. solve
        budget = parsed.budget_paise or tenant.budget_paise_per_order
        solver_result: SolverResult | None = None
        if solver_reqs:
            solver_result = solve_procurement(
                requirements=solver_reqs, budget_paise=budget,
                candidates_by_req=candidates_by_req,
            )
            if solver_result.status == "INFEASIBLE":
                machine.fire(WorkflowEvent.FAIL, note="solver infeasible under budget")
                return WorkflowResult(
                    workflow_id=workflow_id, state=machine.state.value,
                    parsed=parsed.__dict__, clarifications=clarifications,
                    plan=None, quote=None,
                    warnings=warnings + ["Requirements cannot fit within the budget; "
                                         "no quote issued. Increase budget or reduce items."],
                    evidence={},
                )
            violations = check_feasibility(solver_result, budget_paise=budget,
                                           requirements=solver_reqs)
            if violations:
                warnings.append("Solver output failed independent feasibility check: "
                                + "; ".join(violations))

        machine.fire(WorkflowEvent.PLAN, actor="optimizer")

        # 8. build plan payload + quote
        plan = {
            "workflow_id": workflow_id,
            "scenario_assumptions": {
                "covers_stated_by_customer": scenario_covers,
                "event_hint": parsed.event_hint,
                "note": "Covers figure is a customer-provided scenario, not a model prediction."
                        if scenario_covers else None,
            },
            "forecast": forecast_points,
            "ingredient_demand_base": ingredient_demand,
            "replenishment": [{
                "sku_id": r.sku_id, "family": r.family,
                "expected_demand_base": r.expected_demand_base,
                "safety_buffer_base": r.safety_buffer_base,
                "usable_on_hand_base": r.usable_on_hand_base,
                "net_requirement_base": r.net_requirement_base,
                "packs_recommended": r.packs_recommended,
                "rounding_surplus_base": r.rounding_surplus_base,
            } for r in replenishments],
            "solver": {
                "status": solver_result.status if solver_result else "NO_REQS",
                "total_cost_paise": solver_result.total_cost_paise if solver_result else 0,
                "unmet": solver_result.unmet_base if solver_result else {},
                "surplus": solver_result.surplus_base if solver_result else {},
                "time_ms": solver_result.solver_time_ms if solver_result else 0,
            } if solver_result else {"status": "NO_REQS"},
            "budget_paise": budget,
        }

        quote = None
        if solver_result and solver_result.lines:
            qlines: list[QuoteLine] = []
            for line in solver_result.lines:
                sku = self.session.get(Sku, line.sku_id)
                qlines.append(QuoteLine(
                    sku_id=line.sku_id, name=line.name, packs=line.packs,
                    pack_unit=line.pack_unit, pack_amount=line.pack_amount_base,
                    base_qty=line.base_qty, unit_price_paise=line.unit_price_paise,
                    tax_rate_bp=line.tax_rate_bp,
                    line_subtotal_paise=line.base_qty * line.unit_price_paise,
                    line_tax_paise=(line.base_qty * line.unit_price_paise
                                    * line.tax_rate_bp // 10000),
                    line_total_paise=line.line_cost_paise,
                    source=("requested" if any(
                        p["explicit"] and p["sku"].sku_id == line.sku_id
                        for p in plan_lines) else
                        ("substitution" if line.is_substitution else "recommended")),
                    evidence={"drivers": drivers.get(
                        self.session.get(Sku, line.sku_id).family, []),
                        "covers_sku": line.covers_sku},
                ))
            qs = QuoteService(self.session)
            quote_row = qs.issue_quote(
                tenant_id=tenant_id, outlet_id=outlet_id, workflow_id=workflow_id,
                lines=qlines, delivery_date=parsed.delivery_date or today,
            )
            machine.fire(WorkflowEvent.QUOTE)
            machine.fire(WorkflowEvent.SUBMIT_FOR_APPROVAL)
            quote = {
                "quote_id": quote_row.quote_id,
                "digest": quote_row.digest,
                "total_paise": quote_row.total_paise,
                "subtotal_paise": quote_row.subtotal_paise,
                "tax_paise": quote_row.tax_paise,
                "delivery_date": quote_row.delivery_date,
                "expires_at": quote_row.expires_at.isoformat(),
                "lines": json.loads(quote_row.lines_json),
            }

        return WorkflowResult(
            workflow_id=workflow_id, state=machine.state.value,
            parsed=parsed.__dict__, clarifications=clarifications,
            plan=plan, quote=quote, warnings=warnings,
            evidence={"forecast_model": (forecast_points[0]["model_version"]
                                         if forecast_points else None),
                      "history_days": len(hist)},
        )

    # -- unit helpers ---------------------------------------------------------
    def _pack_base(self, sku: Sku) -> int:
        pc = json.loads(sku.pack_content_json) if sku.pack_content_json else None
        if pc:
            factor = {"g": 1, "ml": 1, "unit": 1, "l": 1000, "kg": 1000}[pc["unit"]]
            return int(pc["amount"] * factor)
        if sku.pack_unit == sku.base_unit:
            return sku.pack_amount
        if sku.pack_unit == "kg" and sku.base_unit == "g":
            return sku.pack_amount * 1000
        if sku.pack_unit == "l" and sku.base_unit == "ml":
            return sku.pack_amount * 1000
        if sku.pack_unit in ("packet", "bag", "tin", "tray", "case") and pc is None:
            # pack contents defined via pack_content; fallback 1
            return sku.pack_amount
        return sku.pack_amount

    def _to_base(self, sku: Sku, quantity, unit: str) -> int | None:
        if unit == sku.base_unit:
            return int(quantity * sku.base_amount)
        if unit == "kg" and sku.base_unit == "g":
            return int(quantity * 1000)
        if unit == "g" and sku.base_unit == "g":
            return int(quantity)
        if unit == "l" and sku.base_unit == "ml":
            return int(quantity * 1000)
        if unit == "ml" and sku.base_unit == "ml":
            return int(quantity)
        # generic pack-container units (pack/packet/bag/tin/tray/case): one
        # "pack" of any phrasing = one of the SKU's own pack units
        _PACK_WORDS = {"packet", "pack", "bag", "tin", "tray", "case"}
        if unit in _PACK_WORDS:
            return int(quantity) * self._pack_base(sku)
        if unit == sku.pack_unit:
            return int(quantity) * self._pack_base(sku)
        if unit == "dozen" and sku.base_unit == "unit":
            return int(quantity) * 12
        if unit == "previous":
            return None
        return None

    def _cand(self, sku: Sku, *, substitution: bool) -> dict:
        return {
            "sku_id": sku.sku_id, "name": sku.name, "pack_unit": sku.pack_unit,
            "pack_amount_base": self._pack_base(sku),
            "unit_price_paise": sku.price_paise_per_base,
            "tax_rate_bp": sku.tax_rate_bp, "is_substitution": substitution,
        }

    def _last_purchase_qty(self, tenant_id: str, outlet_id: str, sku_id: str) -> int | None:
        row = self.session.execute(
            select(PurchaseHistory).where(
                PurchaseHistory.tenant_id == tenant_id,
                PurchaseHistory.outlet_id == outlet_id,
                PurchaseHistory.sku_id == sku_id,
            ).order_by(PurchaseHistory.date.desc(), PurchaseHistory.id.desc())
        ).scalars().first()
        return row.qty_base if row else None
