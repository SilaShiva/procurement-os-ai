"""Catalog entity resolution: aliases first, fuzzy lexical second, with
confidence and reasons. Never invents a SKU; returns candidates for
clarification when confidence is inadequate.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from procurement.db.schema import Sku


@dataclass
class Candidate:
    sku_id: str
    name: str
    score: float
    reasons: list[str] = field(default_factory=list)
    pack_unit: str = ""
    pack_amount: int = 0
    base_unit: str = "g"


class CatalogResolver:
    def __init__(self, session: Session):
        self.session = session

    def _all_skus(self) -> list[Sku]:
        return list(self.session.execute(select(Sku).where(Sku.active == True)).scalars())  # noqa: E712

    def resolve(self, text: str, *, purchase_history_skus: set[str] | None = None,
                min_confidence: float = 0.55) -> tuple[Candidate | None, list[Candidate], bool]:
        """Returns (best, all_candidates, needs_clarification).

        needs_clarification is True when candidates exist but none reaches
        min_confidence, or top two are too close to separate safely.
        """
        history = purchase_history_skus or set()
        norm = text.strip().lower()
        candidates: list[Candidate] = []
        for sku in self._all_skus():
            aliases = json.loads(sku.aliases_json)
            names = [sku.name.lower(), sku.family.replace("_", " ")] + [a.lower() for a in aliases]
            score = 0.0
            reasons = []
            if norm in names:
                score = 1.0
                reasons.append("exact alias/name match")
            elif any(norm == a for a in aliases):
                score = 0.98
                reasons.append("exact alias match")
            else:
                # token overlap
                tokens = set(norm.split())
                name_tokens = set()
                for n in names:
                    name_tokens |= set(n.replace("(", " ").replace(")", " ").split())
                if tokens and name_tokens:
                    overlap = len(tokens & name_tokens) / len(tokens)
                    if overlap > 0:
                        score = max(score, 0.4 + 0.5 * overlap)
                        reasons.append(f"token overlap {overlap:.0%}")
                # substring containment
                for n in names:
                    if len(norm) >= 3 and norm in n:
                        score = max(score, 0.85)
                        reasons.append("substring of product name")
                        break
                    if len(n) >= 3 and n in norm:
                        score = max(score, 0.8)
                        reasons.append("product name contained in request")
                        break
            if sku.sku_id in history and score > 0:
                score = min(1.0, score + 0.1)
                reasons.append("in purchase history")
            if score > 0:
                candidates.append(Candidate(
                    sku_id=sku.sku_id, name=sku.name, score=round(score, 3),
                    reasons=reasons, pack_unit=sku.pack_unit,
                    pack_amount=sku.pack_amount, base_unit=sku.base_unit,
                ))
        candidates.sort(key=lambda c: (-c.score, c.sku_id))
        if not candidates:
            return None, [], False
        best = candidates[0]
        has_strong_reason = any(
            ("exact" in r) or ("substring" in r) or ("contained" in r)
            for r in best.reasons)
        only_weak_overlap = (
            any("token overlap" in r for r in best.reasons) and not has_strong_reason)
        needs_clarification = False
        if best.score < min_confidence or only_weak_overlap:
            needs_clarification = True
        elif len(candidates) > 1 and candidates[1].score >= best.score - 0.05:
            needs_clarification = True
        return best, candidates, needs_clarification

    def resolve_family(self, family: str) -> list[str]:
        return [s.sku_id for s in self._all_skus() if s.family == family]
