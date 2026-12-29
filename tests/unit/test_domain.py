"""Unit tests: money, quantities, state machine, replenishment, optimizer,
parser, catalog resolver."""
from __future__ import annotations

import pytest

from procurement.domain.money import Money, MoneyError
from procurement.domain.quantity import (
    Quantity, QuantityError, Unit, UnitConversion, convert_with_conversions,
)
from procurement.domain.statemachine import (
    TransitionError, WorkflowEvent, WorkflowMachine, WorkflowState,
)
from procurement.optimization.solver import check_feasibility, solve_procurement
from procurement.services.replenishment import compute_replenishment, golden_fixture


# ---------------------------------------------------------------- money ------

class TestMoney:
    def test_rupee_string(self):
        assert Money.rupees("800").paise == 80_000

    def test_float_forbidden(self):
        with pytest.raises(MoneyError):
            Money.rupees(0.1)

    def test_from_major_display_only(self):
        assert Money.from_major(123.45).paise == 12_345

    def test_allocate_sums_back(self):
        parts = Money(1001).allocate([1, 1, 1])
        assert sum(p.paise for p in parts) == 1001

    def test_scaled_half_up(self):
        assert Money(1000).scaled(1, 3).paise == 333
        assert Money(1000).scaled(2, 3).paise == 667

    def test_mul_int_only(self):
        with pytest.raises(MoneyError):
            Money(100) * 1.5

    def test_negative_ok_for_reversals(self):
        assert (Money(500) - Money(700)).paise == -200


# ------------------------------------------------------------ quantities -----

class TestQuantity:
    def test_kg_to_base(self):
        assert Quantity(2.5, Unit.KG).to_base() == 2500

    def test_negative_rejected(self):
        with pytest.raises(QuantityError):
            Quantity(-1, Unit.KG)

    def test_pack_conversion_chain(self):
        conv = UnitConversion("sku", Unit.CASE, 1, Unit.L, 12)
        out = convert_with_conversions(Quantity(2, Unit.CASE), [conv], Unit.L)
        assert out.amount == 24 and out.unit == Unit.L

    def test_cross_dimension_refused(self):
        with pytest.raises(QuantityError):
            convert_with_conversions(Quantity(1, Unit.L), [], Unit.KG)

    def test_base_fraction_rejected(self):
        with pytest.raises(QuantityError):
            Quantity(1.0005, Unit.KG).to_base()


# ---------------------------------------------------------- state machine ----

class TestStateMachine:
    def test_happy_path(self):
        w = WorkflowMachine("w")
        for ev in (WorkflowEvent.PARSE, WorkflowEvent.RESOLVE_CONTEXT,
                   WorkflowEvent.PLAN, WorkflowEvent.QUOTE,
                   WorkflowEvent.SUBMIT_FOR_APPROVAL, WorkflowEvent.APPROVE,
                   WorkflowEvent.EXECUTE, WorkflowEvent.ORDER_CREATED):
            w.fire(ev)
        assert w.state == WorkflowState.ORDERED
        assert w.is_terminal

    def test_illegal_transition(self):
        w = WorkflowMachine("w")
        with pytest.raises(TransitionError):
            w.fire(WorkflowEvent.APPROVE)

    def test_requote_loop(self):
        w = WorkflowMachine("w")
        w.fire(WorkflowEvent.PARSE)
        w.fire(WorkflowEvent.RESOLVE_CONTEXT)
        w.fire(WorkflowEvent.PLAN)
        w.fire(WorkflowEvent.QUOTE)
        w.fire(WorkflowEvent.SUBMIT_FOR_APPROVAL)
        w.fire(WorkflowEvent.QUOTE_INVALIDATED)
        assert w.state == WorkflowState.REQUOTE_REQUIRED
        w.fire(WorkflowEvent.QUOTE)  # fresh quote restarts
        assert w.state == WorkflowState.QUOTED

    def test_history_recorded(self):
        w = WorkflowMachine("w")
        w.fire(WorkflowEvent.PARSE, actor="tester")
        assert w.history[0]["actor"] == "tester"
        assert w.history[0]["from"] == "RECEIVED"


# -------------------------------------------------------- replenishment ------

class TestReplenishment:
    def test_golden_fixture(self):
        g = golden_fixture()
        assert g.net_requirement_base == 19_000
        assert g.packs_recommended == 4
        assert g.rounding_surplus_base == 1_000

    def test_no_order_when_stock_sufficient(self):
        r = compute_replenishment(
            sku_id="x", family="f", expected_demand_base=5_000,
            safety_buffer_base=1_000, usable_on_hand_base=10_000,
            confirmed_inbound_base=0, pack_unit="kg", pack_amount_base=5_000)
        assert r.net_requirement_base == 0 and r.packs_recommended == 0

    def test_inbound_reduces_net(self):
        r = compute_replenishment(
            sku_id="x", family="f", expected_demand_base=20_000,
            safety_buffer_base=0, usable_on_hand_base=5_000,
            confirmed_inbound_base=10_000, pack_unit="kg", pack_amount_base=5_000)
        assert r.net_requirement_base == 5_000 and r.packs_recommended == 1


# -------------------------------------------------------------- optimizer ----

class TestOptimizer:
    CANDS = {
        "tomato": [dict(sku_id="SKU-TOMATO", name="Tomato", pack_unit="kg",
                        pack_amount_base=5_000, unit_price_paise=4, tax_rate_bp=0,
                        is_substitution=False)],
    }

    def test_golden_4_packs(self):
        reqs = [dict(req_id="tomato", required_base=19_000, critical=True)]
        r = solve_procurement(requirements=reqs, budget_paise=80_000,
                              candidates_by_req=self.CANDS)
        assert r.status == "OPTIMAL"
        assert r.lines[0].packs == 4
        assert r.total_cost_paise == 80_000
        assert check_feasibility(r, budget_paise=80_000, requirements=reqs) == []

    def test_infeasible_when_budget_too_small(self):
        reqs = [dict(req_id="tomato", required_base=19_000, critical=True)]
        r = solve_procurement(requirements=reqs, budget_paise=15_000,
                              candidates_by_req=self.CANDS)
        assert r.status == "INFEASIBLE"

    def test_substitution_selected_when_cheaper(self):
        cands = {
            "tomato": [dict(sku_id="SKU-TOMATO", name="Tomato", pack_unit="kg",
                            pack_amount_base=5_000, unit_price_paise=4,
                            tax_rate_bp=0, is_substitution=False),
                       dict(sku_id="SKU-TOMATO-LOC", name="Tomato Local",
                            pack_unit="kg", pack_amount_base=5_000,
                            unit_price_paise=2, tax_rate_bp=0, is_substitution=True)],
        }
        reqs = [dict(req_id="tomato", required_base=19_000, critical=True)]
        r = solve_procurement(requirements=reqs, budget_paise=50_000,
                              candidates_by_req=cands)
        assert r.status == "OPTIMAL" and r.lines[0].sku_id == "SKU-TOMATO-LOC"

    def test_non_critical_may_go_unmet(self):
        cands = {"rice": [dict(sku_id="SKU-RICE", name="Rice", pack_unit="bag",
                               pack_amount_base=25_000, unit_price_paise=9,
                               tax_rate_bp=500, is_substitution=False)]}
        reqs = [dict(req_id="rice", required_base=25_000, critical=False)]
        r = solve_procurement(requirements=reqs, budget_paise=200_000,
                              candidates_by_req=cands)
        assert r.status == "OPTIMAL"
        assert r.unmet_base.get("rice") == 25_000 and r.lines == []

    def test_brute_force_matches_tiny_case(self):
        # brute force enumeration for a single-sku case
        import itertools
        best = None
        for packs in range(0, 10):
            covered = packs * 5_000
            cost = packs * 20_000
            if covered >= 19_000 and cost <= 80_000:
                if best is None or cost < best[1]:
                    best = (packs, cost)
        r = solve_procurement(
            requirements=[dict(req_id="tomato", required_base=19_000, critical=True)],
            budget_paise=80_000, candidates_by_req=self.CANDS)
        assert (r.lines[0].packs, r.total_cost_paise) == best
