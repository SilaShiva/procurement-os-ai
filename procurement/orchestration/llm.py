"""LLM adapter layer. Default provider is a deterministic rule-driven parser
(no network, no API key) so the demo is fully offline and reproducible.
Live providers (OpenAI-compatible, Anthropic) are opt-in via config.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ParsedRequest:
    intent: str                       # order | suggestion | reorder | budget_only
    items: list[dict]                 # {raw, quantity, unit, family_hint, explicit: bool}
    budget_paise: int | None
    delivery_date: str | None         # ISO
    covers_scenario: int | None       # explicit customer-stated covers
    event_hint: bool
    previous_order_ref: str | None    # "last" | None
    language: str
    ambiguities: list[str] = field(default_factory=list)
    raw_text: str = ""
    provider: str = "fixture"


# number words (Hindi/Hinglish/English) -> int
_NUM_WORDS = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "panch": 5, "paanch": 5,
    "cheh": 6, "chhe": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "bees": 20,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30,
    "fifty": 50, "hundred": 100,
}

_UNIT_WORDS = {
    "kilo": "kg", "kilos": "kg", "kg": "kg", "kgs": "kg",
    "gram": "g", "grams": "g", "gm": "g", "g": "g",
    "litre": "l", "litres": "l", "liter": "l", "liters": "l", "l": "l",
    "packet": "packet", "packets": "packet", "pack": "pack", "packs": "pack",
    "case": "case", "cases": "case", "crate": "case", "bag": "bag", "bags": "bag",
    "tin": "tin", "tins": "tin", "tray": "tray", "trays": "tray",
    "dozen": "dozen", "unit": "unit", "units": "unit", "piece": "unit",
}

_PRODUCT_HINTS = [
    # hint phrase -> ingredient family
    ("pyaz", "onion"), ("onion", "onion"), ("kanda", "onion"),
    ("tamatar", "tomato"), ("tomato", "tomato"), ("tomatoes", "tomato"),
    ("aloo", "potato"), ("potato", "potato"), ("batata", "potato"),
    ("lasun", "garlic"), ("lehsun", "garlic"), ("garlic", "garlic"),
    ("adrak", "ginger"), ("ginger", "ginger"),
    ("mirch", "green_chilli"), ("chilli", "green_chilli"),
    ("dhania", "coriander"), ("coriander", "coriander"), ("kothmir", "coriander"),
    ("nimbu", "lemon"), ("lemon", "lemon"), ("limbu", "lemon"),
    ("butter", "butter"), ("makhan", "butter"),
    ("paneer", "paneer"), ("cottage cheese", "paneer"),
    ("cream", "cream"), ("malai", "cream"),
    ("dahi", "curd"), ("curd", "curd"), ("yogurt", "curd"),
    ("chawal", "rice"), ("rice", "rice"), ("basmati", "rice"),
    ("atta", "atta"), ("flour", "atta"),
    ("tel", "oil"), ("oil", "oil"),
    ("namak", "salt"), ("salt", "salt"),
    ("cheeni", "sugar"), ("sugar", "sugar"), ("sakkhar", "sugar"),
    ("haldi", "turmeric"), ("turmeric", "turmeric"),
    ("garam masala", "garam_masala"), ("masala", "garam_masala"),
    ("chicken", "chicken"), ("murgh", "chicken"),
    ("anda", "egg"), ("egg", "egg"), ("eggs", "egg"),
    ("box", "packaging_box"), ("packing box", "packaging_box"),
    ("paper bag", "packaging_bag"), ("carry bag", "packaging_bag"),
]


class FixtureParser:
    """Deterministic Hinglish/English parser. No network. Seeded rules."""

    provider = "fixture"

    def parse(self, text: str, *, today_iso: str | None = None) -> ParsedRequest:
        low = " " + text.lower().strip() + " "
        ambiguities: list[str] = []
        items: list[dict] = []
        used_spans: list[tuple[int, int]] = []

        # budget
        budget = None
        m = re.search(r"(?:budget\s*(?:hai|is)?\s*)?[₹]?(\d[\d,]*(?:\.\d+)?)\s*(?:rupees|rs|₹)?\s*(?:se\s*zyada|zyada|max|maximum|cap(?:ped)?(?:\s*at)?|budget\s*nahi)", low)
        if m:
            budget = int(float(m.group(1).replace(",", "")) * 100)
        if budget is None:
            m = re.search(r"(?:within|max(?:imum)?|cap(?:ped)?(?:\s*(?:total\s*)?at)?|budget\s*(?:of|is)?)\s*(?:total\s*)?[₹]?(\d[\d,]*)", low)
            if m is None:
                m = re.search(r"[₹](\d[\d,]*)|\b(\d[\d,]*)\s*(?:rupees|rs)\b", low)
                if m:
                    budget = int(float((m.group(1) or m.group(2)).replace(",", "")) * 100)
            if m is not None and budget is None:
                budget = int(float(m.group(1).replace(",", "")) * 100)

        # covers scenario
        covers = None
        m = re.search(r"(\d+)\s*(?:customers|covers|log|guests)", low)
        if m:
            covers = int(m.group(1))

        # delivery date
        delivery = today_iso
        if "kal" in low or "tomorrow" in low:
            from datetime import date, timedelta
            base = date.fromisoformat(today_iso) if today_iso else date.today()
            delivery = (base + timedelta(days=1)).isoformat()

        # event hint
        event_hint = bool(re.search(r"(event|party|function|shaadi|wedding|conference)\s*(?:bhi\s*)?(?:hai|ha|nearby|paas)?", low))

        # previous-order reference
        prev_ref = None
        if re.search(r"(pichli\s*baar|last\s*time|wahi|same\s+as\s+last|repeat\s+last|pichla)", low):
            prev_ref = "last"

        # explicit items: "<qty> <unit> <product>" or "<qty> <product>"
        item_pat = re.compile(
            r"(\d+|ek|do|teen|char|chaar|panch|paanch|cheh|chhe|saat|aath|nau|das|bees|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty)\s+"
            r"(kilo|kilos|kg|kgs|grams|gram|gm|g|litres|litre|liters|liter|l|packets|packet|packs|pack|cases|case|crates|crate|bags|bag|tins|tin|trays|tray|dozen|units|unit|pieces|piece)?\s*"
            r"(?:of\s+)?"
            r"([a-z ]{3,40}?)(?=\s*(?:,|aur|and|bhi|chahiye|definitely|for\b|within\b|tomorrow\b|kal\b|\d|$))",
        )
        for match in item_pat.finditer(low):
            qty_s, unit_s, rest = match.group(1), match.group(2), match.group(3)
            rest_clean = rest.strip(" ,.")
            if not rest_clean:
                continue
            qty = _NUM_WORDS.get(qty_s)
            if qty is None:
                try:
                    qty = int(qty_s)
                except ValueError:
                    continue
            unit = _UNIT_WORDS.get(unit_s, "unit") if unit_s else "unit"
            family = None
            for hint, fam in _PRODUCT_HINTS:
                if hint in rest_clean:
                    family = fam
                    break
            if family is None:
                continue
            span = (match.start(), match.end())
            if any(not (span[1] <= s or span[0] >= e) for s, e in used_spans):
                continue
            used_spans.append(span)
            items.append({
                "raw": rest_clean, "quantity": qty, "unit": unit,
                "family_hint": family, "explicit": True,
                "semantics": "purchase" if ("chahiye" in low or "definitely" in low)
                             else "purchase",
            })

        # "pichli baar wala <product>" pattern (previous-order product reference)
        for m in re.finditer(
            r"(pichli\s*baar|pichla|last\s*time)\s*wala\s+([a-z ]{3,30}?)"
            r"(?=\s*(?:bhejna|chahiye|bhi|dena|,|\d|$))", low,
        ):
            rest_clean = m.group(2).strip(" ,.")
            family = None
            for hint, fam in _PRODUCT_HINTS:
                if hint in rest_clean:
                    family = fam
                    break
            if family:
                items.append({
                    "raw": rest_clean, "quantity": None, "unit": "previous",
                    "family_hint": family, "explicit": True,
                    "semantics": "purchase",
                    "previous_order_reference": True,
                })
        # reversed pattern: "for <product>, <qty> <unit>" (repeat/reorder style)
        for m in re.finditer(
            r"\bfor\s+([a-z ]{3,30}?),\s*"
            r"(\d+|ek|do|teen|char|chaar|panch|paanch|cheh|chhe|saat|aath|nau|das|bees|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty)\s*"
            r"(kilo|kilos|kg|kgs|grams|gram|gm|g|litres|litre|liters|liter|l|packets|packet|packs|pack|cases|case|crates|crate|bags|bag|tins|tin|trays|tray|dozen|units|unit|pieces|piece)?\b",
            low,
        ):
            rest_clean = m.group(1).strip(" ,.")
            qty = _NUM_WORDS.get(m.group(2))
            if qty is None:
                try:
                    qty = int(m.group(2))
                except ValueError:
                    continue
            unit = _UNIT_WORDS.get(m.group(3), "unit") if m.group(3) else "unit"
            family = None
            for hint, fam in _PRODUCT_HINTS:
                if hint in rest_clean:
                    family = fam
                    break
            if family:
                items.append({
                    "raw": rest_clean, "quantity": qty, "unit": unit,
                    "family_hint": family, "explicit": True,
                    "semantics": "purchase",
                })

        intent = "order" if items else ("suggestion" if covers or "suggest" in low else "suggestion")
        if prev_ref and not items:
            intent = "reorder"
        elif any(i.get("previous_order_reference") for i in items):
            intent = "order"

        # language detection
        lang = "en"
        hinglish_markers = ["kal", "chahiye", "bhi", "wala", "karo", "bhejna", "aur",
                            "zyada", "pichli", "pyaz", "tamatar", "kilos" ]
        hindi_words = sum(1 for mk in hinglish_markers if mk in low)
        if hindi_words >= 1:
            lang = "hi-en"

        return ParsedRequest(
            intent=intent, items=items, budget_paise=budget,
            delivery_date=delivery, covers_scenario=covers, event_hint=event_hint,
            previous_order_ref=prev_ref, language=lang,
            ambiguities=ambiguities, raw_text=text, provider=self.provider,
        )
