"""Money as integer paise. Binary floating point is never used for money.

All monetary amounts in ProcurementOS AI are represented as ``Money`` — an
immutable wrapper over a Python ``int`` counted in paise (1 INR = 100 paise).
Rounding is explicit, banker-safe and always rounds half away from zero on a
per-line basis (documented rounding policy, ADR-002).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


class MoneyError(ValueError):
    """Raised on invalid money construction or incompatible arithmetic."""


def _to_paise(value: int | str | Decimal | float, *, allow_float: bool = False) -> int:
    if isinstance(value, bool):
        raise MoneyError("bool is not a money value")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            d = Decimal(value)
        except Exception as exc:  # noqa: BLE001
            raise MoneyError(f"invalid money string: {value!r}") from exc
        return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if isinstance(value, Decimal):
        return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if isinstance(value, float):
        if not allow_float:
            # Floats are rejected by default: 0.1 + 0.2 style errors must not
            # silently enter the ledger. Use Money.from_major_decimal().
            raise MoneyError(
                "float money is forbidden; pass int paise, int rupees or a str/Decimal"
            )
        d = Decimal(str(value))
        return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    raise MoneyError(f"unsupported money type: {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class Money:
    """Immutable amount in paise."""

    paise: int

    def __post_init__(self) -> None:
        if not isinstance(self.paise, int) or isinstance(self.paise, bool):
            raise MoneyError("paise must be int")

    # -- constructors -------------------------------------------------------
    @staticmethod
    def zero() -> "Money":
        return Money(0)

    @staticmethod
    def rupees(value: int | str | Decimal) -> "Money":
        return Money(_to_paise(value) )

    @staticmethod
    def from_major(value: float) -> "Money":
        """Escape hatch for display-layer floats only (e.g. chart data)."""
        return Money(_to_paise(value, allow_float=True))

    # -- arithmetic ---------------------------------------------------------
    def __add__(self, other: "Money") -> "Money":
        _require_money(other)
        return Money(self.paise + other.paise)

    def __sub__(self, other: "Money") -> "Money":
        _require_money(other)
        return Money(self.paise - other.paise)

    def __mul__(self, factor: int) -> "Money":
        if not isinstance(factor, int) or isinstance(factor, bool):
            raise MoneyError("Money may only be multiplied by an int")
        return Money(self.paise * factor)

    __rmul__ = __mul__

    def scaled(self, numerator: int, denominator: int) -> "Money":
        """Exact rational scaling with explicit half-up rounding of paise."""
        if denominator == 0:
            raise MoneyError("denominator must be non-zero")
        product = Decimal(self.paise) * Decimal(numerator) / Decimal(denominator)
        return Money(int(product.quantize(Decimal("1"), rounding=ROUND_HALF_UP)))

    def allocate(self, ratios: list[int]) -> list["Money"]:
        """Split across ratios with the remainder distributed to the first
        largest-part lines so the parts always sum back to the original."""
        if not ratios or any(r < 0 for r in ratios):
            raise MoneyError("ratios must be non-negative and non-empty")
        total = sum(ratios)
        if total == 0:
            raise MoneyError("ratio total must be positive")
        raw = [Decimal(self.paise) * Decimal(r) / Decimal(total) for r in ratios]
        floors = [int(x.to_integral_value(rounding="ROUND_FLOOR")) for x in raw]
        remainder = self.paise - sum(floors)
        order = sorted(range(len(raw)), key=lambda i: raw[i] - floors[i], reverse=True)
        for i in order[:remainder]:
            floors[i] += 1
        return [Money(p) for p in floors]

    # -- comparison ---------------------------------------------------------
    def __lt__(self, other: "Money") -> bool:
        _require_money(other)
        return self.paise < other.paise

    def __le__(self, other: "Money") -> bool:
        _require_money(other)
        return self.paise <= other.paise

    def __gt__(self, other: "Money") -> bool:
        _require_money(other)
        return self.paise > other.paise

    def __ge__(self, other: "Money") -> bool:
        _require_money(other)
        return self.paise >= other.paise

    def is_positive(self) -> bool:
        return self.paise > 0

    def is_nonnegative(self) -> bool:
        return self.paise >= 0

    # -- display ------------------------------------------------------------
    @property
    def rupees_display(self) -> str:
        sign = "-" if self.paise < 0 else ""
        p = abs(self.paise)
        return f"{sign}₹{p // 100:,}.{p % 100:02d}"

    def to_dict(self) -> dict:
        return {"paise": self.paise}


def _require_money(other: object) -> None:
    if not isinstance(other, Money):
        raise MoneyError(f"operation requires Money, got {type(other).__name__}")
