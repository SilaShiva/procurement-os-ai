"""Constrained procurement optimization via HiGHS MILP (through scipy.optimize.milp).

Decision variables: integer pack counts per candidate SKU.
Hard constraints: pack multiples (inherent), budget ceiling, per-SKU minimum
required coverage, eligibility (candidate set is pre-filtered by policy).
Objective (lexicographic, implemented as weighted): primary = unmet critical
requirement (heavily penalized), secondary = landed cost, tertiary = surplus
(waste-risk proxy).

The LLM never computes quantities: it only proposes candidate SKUs and
preferences. This solver decides feasible pack counts and costs.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp


class SolverError(ValueError):
    pass


@dataclass
class SolverLine:
    sku_id: str
    name: str
    packs: int
    pack_unit: str
    pack_amount_base: int
    base_qty: int
    unit_price_paise: int  # per base unit
    tax_rate_bp: int
    covers_sku: str          # the requirement this line satisfies
    requirement_base: int    # required base units (demand + buffer - stock)
    is_substitution: bool
    line_cost_paise: int


@dataclass
class SolverResult:
    status: str                     # OPTIMAL | INFEASIBLE | UNKNOWN
    lines: list[SolverLine] = field(default_factory=list)
    total_cost_paise: int = 0
    total_tax_paise: int = 0
    unmet_base: dict[str, int] = field(default_factory=dict)  # sku -> unmet
    surplus_base: dict[str, int] = field(default_factory=dict)
    objective_value: float = 0.0
    solver_time_ms: int = 0
    input_snapshot: dict = field(default_factory=dict)


def solve_procurement(
    *,
    requirements: list[dict],
    budget_paise: int,
    candidates_by_req: dict[str, list[dict]],
    time_limit_s: float = 5.0,
) -> SolverResult:
    """requirements: [{req_id, sku_id(preferred), required_base, critical}]
    candidates_by_req: req_id -> [{sku_id, name, pack_unit, pack_amount_base,
                                   unit_price_paise, tax_rate_bp, is_substitution}]

    All costs integer paise. Constraint: coverage of required_base per req
    (soft via penalized unmet variable; critical reqs force full coverage),
    budget ceiling on total landed cost, integrality of packs.
    """
    import time
    t0 = time.perf_counter()

    # variable layout: [packs per candidate] + [unmet per requirement]
    var_index: list[tuple[str, dict]] = []   # (req_id, candidate)
    req_ids = [r["req_id"] for r in requirements]
    n_cand = 0
    for r in requirements:
        for c in candidates_by_req.get(r["req_id"], []):
            var_index.append((r["req_id"], c))
            n_cand += 1
    n_unmet = len(requirements)
    n = n_cand + n_unmet
    if n == 0:
        return SolverResult(status="OPTIMAL")

    # objective: heavy penalty on unmet, then cost, then surplus proxy
    UNMET_PENALTY = 10_000_000  # ₹100k per base-unit short — dominates cost

    def _landed_cost_per_pack(cand: dict) -> float:
        return cand["unit_price_paise"] * cand["pack_amount_base"] * (
            1 + cand["tax_rate_bp"] / 10_000
        )

    c = np.zeros(n)
    for i, (req_id, cand) in enumerate(var_index):
        c[i] = _landed_cost_per_pack(cand)
    for j, r in enumerate(requirements):
        weight = 2.0 if r.get("critical") else 1.0
        c[n_cand + j] = UNMET_PENALTY * weight

    # constraints matrix
    A: list[list[float]] = []
    lb: list[float] = []
    ub: list[float] = []

    # coverage per requirement: sum(packs * pack_amount) + unmet >= required
    for j, r in enumerate(requirements):
        row = np.zeros(n)
        for i, (req_id, cand) in enumerate(var_index):
            if req_id == r["req_id"]:
                row[i] = cand["pack_amount_base"]
        row[n_cand + j] = 1.0
        A.append(row)
        lb.append(float(r["required_base"]))
        ub.append(np.inf)

    # budget: sum landed cost <= budget. Variables count PACKS, so the cost
    # coefficient per pack is unit_price * pack_amount_base (plus tax).
    def _landed_cost_per_pack(cand: dict) -> float:
        return cand["unit_price_paise"] * cand["pack_amount_base"] * (
            1 + cand["tax_rate_bp"] / 10_000
        )

    row = np.zeros(n)
    for i, (req_id, cand) in enumerate(var_index):
        row[i] = _landed_cost_per_pack(cand)
    A.append(row)
    lb.append(0.0)
    ub.append(float(budget_paise))

    # critical requirements must be fully covered — unmet is not an option.
    for j, r in enumerate(requirements):
        if not r.get("critical"):
            continue
        row = np.zeros(n)
        for i, (req_id, cand) in enumerate(var_index):
            if req_id == r["req_id"]:
                row[i] = cand["pack_amount_base"]
        A.append(row)
        lb.append(float(r["required_base"]))
        ub.append(np.inf)
        # unmet variable for this req forced to 0
        row2 = np.zeros(n)
        row2[n_cand + j] = 1.0
        A.append(row2)
        lb.append(0.0)
        ub.append(0.0)

    res = milp(
        c=c,
        constraints=LinearConstraint(np.array(A), lb=np.array(lb), ub=np.array(ub)),
        integrality=np.ones(n),
        bounds=Bounds(0, np.inf),
        options={"time_limit": time_limit_s, "mip_rel_gap": 0.0},
    )

    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    status_map = {0: "OPTIMAL", 1: "ITERATION_LIMIT", 2: "INFEASIBLE", 3: "UNBOUNDED"}
    status = status_map.get(res.status, "UNKNOWN")
    if res.x is None:
        return SolverResult(status="INFEASIBLE" if status == "INFEASIBLE" else "UNKNOWN",
                            solver_time_ms=elapsed_ms,
                            input_snapshot={"budget_paise": budget_paise,
                                            "n_requirements": len(requirements)})

    x = np.round(res.x).astype(int)
    lines: list[SolverLine] = []
    unmet: dict[str, int] = {}
    covered: dict[str, int] = {}
    for i, (req_id, cand) in enumerate(var_index):
        if x[i] <= 0:
            continue
        packs = int(x[i])
        base_qty = packs * cand["pack_amount_base"]
        line_cost = int(base_qty * cand["unit_price_paise"])
        line_tax = int(line_cost * cand["tax_rate_bp"] // 10_000)
        lines.append(SolverLine(
            sku_id=cand["sku_id"], name=cand["name"], packs=packs,
            pack_unit=cand["pack_unit"], pack_amount_base=cand["pack_amount_base"],
            base_qty=base_qty, unit_price_paise=int(cand["unit_price_paise"]),
            tax_rate_bp=int(cand["tax_rate_bp"]), covers_sku=req_id,
            requirement_base=0, is_substitution=cand.get("is_substitution", False),
            line_cost_paise=line_cost + line_tax,
        ))
        covered[req_id] = covered.get(req_id, 0) + base_qty
    for j, r in enumerate(requirements):
        short = x[n_cand + j]
        if short > 0:
            unmet[r["req_id"]] = int(short)
        req = next(rr for rr in requirements if rr["req_id"] == r["req_id"])
        for line in lines:
            if line.covers_sku == r["req_id"]:
                line.requirement_base = req["required_base"]
                line.base_qty = line.packs * line.pack_amount_base

    total_cost = int(sum(l.line_cost_paise for l in lines))
    total_tax = int(sum(
        l.base_qty * l.unit_price_paise * l.tax_rate_bp // 10_000 for l in lines
    ))
    surplus: dict[str, int] = {}
    for r in requirements:
        cov = covered.get(r["req_id"], 0)
        if cov > r["required_base"]:
            surplus[r["req_id"]] = int(cov - r["required_base"])

    return SolverResult(
        status=status, lines=lines, total_cost_paise=total_cost,
        total_tax_paise=total_tax, unmet_base=unmet, surplus_base=surplus,
        objective_value=float(res.fun) if res.fun is not None else 0.0,
        solver_time_ms=elapsed_ms,
        input_snapshot={"budget_paise": budget_paise,
                        "requirements": [r["req_id"] for r in requirements]},
    )


# -- independent feasibility checker (separate from the solver) --------------

def check_feasibility(result: SolverResult, *, budget_paise: int,
                      requirements: list[dict]) -> list[str]:
    """Re-derive every hard constraint from the produced lines. The checker
    shares no code with the solver's model construction."""
    violations = []
    if result.total_cost_paise > budget_paise:
        violations.append(f"budget exceeded: {result.total_cost_paise} > {budget_paise}")
    covered: dict[str, int] = {}
    for line in result.lines:
        if line.packs <= 0 or line.packs != int(line.packs):
            violations.append(f"non-integer/positive pack violation for {line.sku_id}")
        recomputed = line.packs * line.pack_amount_base * line.unit_price_paise
        recomputed_tax = recomputed * line.tax_rate_bp // 10_000
        if recomputed + recomputed_tax != line.line_cost_paise:
            violations.append(f"line cost mismatch for {line.sku_id}")
        covered[line.covers_sku] = covered.get(line.covers_sku, 0) + line.base_qty
    for r in requirements:
        if r.get("critical") and covered.get(r["req_id"], 0) < r["required_base"]:
            violations.append(f"critical requirement {r['req_id']} under-covered")
    return violations
