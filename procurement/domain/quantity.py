"""Quantities in base integer units with catalog-backed dimensional conversion.

Base units: grams (mass), millilitres (volume), count (discrete items).
Derived display units (kg, litre, dozen, case, pack …) always convert through
a catalog-backed conversion record — never through an implicit density
assumption. 1 litre ≠ 1 kilogram; refusing that conversion is a hard rule.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Dimension(str, Enum):
    MASS = "mass"
    VOLUME = "volume"
    COUNT = "count"


class Unit(str, Enum):
    # mass
    G = "g"
    KG = "kg"
    # volume
    ML = "ml"
    L = "l"
    # count
    UNIT = "unit"  # single discrete item
    DOZEN = "dozen"
    PACK = "pack"  # catalog-defined pack -> needs explicit conversion
    CASE = "case"  # catalog-defined case -> needs explicit conversion
    PACKET = "packet"  # catalog-defined packet -> needs explicit conversion

    @property
    def dimension(self) -> Dimension:
        return _DIMENSIONS[self]


_DIMENSIONS: dict[Unit, Dimension] = {
    Unit.G: Dimension.MASS,
    Unit.KG: Dimension.MASS,
    Unit.ML: Dimension.VOLUME,
    Unit.L: Dimension.VOLUME,
    Unit.UNIT: Dimension.COUNT,
    Unit.DOZEN: Dimension.COUNT,
    Unit.PACK: Dimension.COUNT,  # dimension fixed only via conversion record
    Unit.CASE: Dimension.COUNT,
    Unit.PACKET: Dimension.COUNT,
}

# Canonical SI factors for base-unit conversion (mass -> grams etc.)
_SI_FACTORS: dict[Unit, int] = {
    Unit.G: 1,
    Unit.KG: 1000,
    Unit.ML: 1,
    Unit.L: 1000,
    Unit.UNIT: 1,
    Unit.DOZEN: 12,
}


class QuantityError(ValueError):
    """Raised on invalid quantities or dimension-incompatible conversions."""


@dataclass(frozen=True, slots=True)
class Quantity:
    """An amount expressed in an explicit unit."""

    amount: float
    unit: Unit

    def __post_init__(self) -> None:
        if isinstance(self.amount, bool) or not isinstance(self.amount, (int, float)):
            raise QuantityError("amount must be a number")
        if self.amount < 0:
            raise QuantityError("quantity cannot be negative")
        if not isinstance(self.unit, Unit):
            raise QuantityError(f"unknown unit: {self.unit!r}")

    def to_base(self) -> int:
        """Base integer units: grams, millilitres or count.

        Non-SI units (pack/case/packet) have no implicit base conversion and
        must go through the catalog-backed converter instead.
        """
        factor = _SI_FACTORS.get(self.unit)
        if factor is None:
            raise QuantityError(
                f"unit {self.unit.value!r} has no implicit base conversion; "
                "use catalog-backed conversion"
            )
        base = self.amount * factor
        if abs(base - round(base)) > 1e-9:
            raise QuantityError(
                f"{self.amount} {self.unit.value} does not resolve to a whole "
                "base unit; ask for clarification"
            )
        return int(round(base))

    @staticmethod
    def from_base(base: int, unit: Unit) -> "Quantity":
        factor = _SI_FACTORS.get(unit)
        if factor is None:
            raise QuantityError(f"unit {unit.value!r} is not a base-unit view")
        if base % factor != 0:
            # e.g. 1500 g -> 1.5 kg is fine, but only if exact on the base grid
            raise QuantityError(f"base amount {base} is not a whole multiple of {unit.value}")
        return Quantity(base // factor, unit)


@dataclass(frozen=True, slots=True)
class UnitConversion:
    """A catalog-backed conversion between two units of one SKU.

    Example: ``Quantity(1, Unit.CASE)`` of cooking oil = ``Quantity(12, Unit.L)``.
    """

    sku_id: str
    from_unit: Unit
    from_amount: float
    to_unit: Unit
    to_amount: float

    def __post_init__(self) -> None:
        for q in (self.from_unit, self.to_unit):
            if not isinstance(q, Unit):
                raise QuantityError("conversion units must be Unit enum members")
        if self.from_amount <= 0 or self.to_amount <= 0:
            raise QuantityError("conversion amounts must be positive")

    def convert(self, qty: Quantity) -> Quantity:
        if qty.unit != self.from_unit:
            raise QuantityError(
                f"conversion is defined for {self.from_unit.value!r}, got {qty.unit.value!r}"
            )
        # Pack units (case/pack/packet) are catalog-resolved containers whose
        # content dimension is whatever the conversion record says; the guard
        # below only blocks base-unit cross-dimension conversions (l -> kg).
        _PACK = {Unit.PACK, Unit.CASE, Unit.PACKET}
        base_cross = (
            qty.unit not in _PACK
            and self.to_unit not in _PACK
            and qty.unit.dimension != self.to_unit.dimension
        )
        if base_cross:
            raise QuantityError(
                f"dimension mismatch: {qty.unit.value} is {qty.unit.dimension.value}, "
                f"{self.to_unit.value} is {self.to_unit.dimension.value}"
            )
        result = qty.amount * (self.to_amount / self.from_amount)
        if abs(result - round(result)) > 1e-9:
            raise QuantityError(
                "conversion produces a fractional amount that is not representable; "
                "adjust the requested quantity"
            )
        return Quantity(int(round(result)), self.to_unit)


def convert_with_conversions(
    qty: Quantity, conversions: list[UnitConversion], target_unit: Unit
) -> Quantity:
    """Convert through a chain of catalog conversions (single-hop supported)."""
    if qty.unit == target_unit:
        return qty
    _PACK_UNITS = {Unit.PACK, Unit.CASE, Unit.PACKET}
    crosses_base_dimensions = (
        qty.unit not in _PACK_UNITS
        and target_unit not in _PACK_UNITS
        and qty.unit.dimension != target_unit.dimension
    )
    if crosses_base_dimensions:
        raise QuantityError(
            f"cannot convert {qty.unit.dimension.value} to {target_unit.dimension.value}; "
            "a litre is not a kilogram"
        )
    for conv in conversions:
        if conv.from_unit == qty.unit and conv.to_unit == target_unit:
            return conv.convert(qty)
        if conv.to_unit == qty.unit and conv.from_unit == target_unit:
            inverse = UnitConversion(
                sku_id=conv.sku_id,
                from_unit=conv.to_unit,
                from_amount=conv.to_amount,
                to_unit=conv.from_unit,
                to_amount=conv.from_amount,
            )
            return inverse.convert(qty)
    raise QuantityError(
        f"no catalog-backed conversion from {qty.unit.value!r} to {target_unit.value!r} "
        "for this SKU"
    )
