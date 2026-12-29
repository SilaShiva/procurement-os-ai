"""Parser and catalog resolver unit tests."""
from __future__ import annotations

from procurement.orchestration.llm import FixtureParser
from procurement.services.catalog_resolver import CatalogResolver


class TestParser:
    def setup_method(self):
        self.p = FixtureParser()

    def test_flagship_hinglish(self):
        r = self.p.parse(
            "Kal lunch aur dinner mila ke 250 customers expected hain. Nearby ek "
            "event bhi hai. 20 kilo pyaz aur 10 kilo tamatar definitely chahiye. "
            "Budget ₹25,000 se zyada nahi hona chahiye. Jo rice last time liya tha "
            "wahi lena.", today_iso="2026-12-28")
        assert r.covers_scenario == 250
        assert r.budget_paise == 2_500_000
        assert r.delivery_date == "2026-12-29"
        assert r.event_hint is True
        assert r.previous_order_ref == "last"
        assert r.language == "hi-en"
        fams = {i["family_hint"]: i for i in r.items}
        assert fams["onion"]["quantity"] == 20 and fams["onion"]["unit"] == "kg"
        assert fams["tomato"]["quantity"] == 10

    def test_english_order(self):
        r = self.p.parse(
            "Need 15 kg boneless chicken and 3 cases of cooking oil for Friday; "
            "no brand substitution.", today_iso="2026-12-28")
        fams = {i["family_hint"]: i for i in r.items}
        assert fams["chicken"]["quantity"] == 15
        assert fams["oil"]["quantity"] == 3
        assert r.language == "en"

    def test_previous_order_item(self):
        r = self.p.parse(
            "Kal 5 packet butter aur pichli baar wala chawal bhejna.",
            today_iso="2026-12-28")
        prev = [i for i in r.items if i.get("previous_order_reference")]
        assert prev and prev[0]["family_hint"] == "rice"

    def test_reorder_intent(self):
        r = self.p.parse("Repeat last Monday order", today_iso="2026-12-28")
        assert r.intent == "reorder"

    def test_suggestion_intent(self):
        r = self.p.parse("suggest order for tomorrow", today_iso="2026-12-28")
        assert r.intent == "suggestion"

    def test_budget_rupees_suffix(self):
        r = self.p.parse("Buy 4 packs of tomatoes tomorrow within 1000 rupees",
                         today_iso="2026-12-28")
        assert r.budget_paise == 100_000


class TestResolver:
    def test_exact_alias(self, db):
        r = CatalogResolver(db)
        best, candidates, needs = r.resolve("pyaz")
        assert best.sku_id == "SKU-ONION-RED" and not needs

    def test_near_identical_packs_need_clarification(self, db):
        # two rice SKUs share family; a bare "rice" should trigger clarification
        r = CatalogResolver(db)
        best, candidates, needs = r.resolve("rice")
        assert len(candidates) >= 2
        assert needs is True

    def test_unknown_product(self, db):
        r = CatalogResolver(db)
        best, candidates, needs = r.resolve("mousetrap premium xl")
        # weak token-overlap candidates exist ("premium" matched a paneer SKU)
        # but the resolver must demand clarification, never auto-select
        assert needs is True
