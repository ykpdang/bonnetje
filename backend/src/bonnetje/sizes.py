"""AH sales unit sizes as quantities, for prices per kilogram or litre.

AH gives a product's size as text, such as "500 g", "1,5 l", "6 x 330 ml" or "ca. 450 g".
parse_size turns a weight or volume into grams or millilitres. Sizes that count pieces
("per stuk", "5 stuks") or are anything else have no quantity.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

type BaseUnit = Literal["g", "ml"]
type PriceUnit = Literal["kg", "l"]

_UNITS: dict[str, tuple[Decimal, BaseUnit]] = {
    "g": (Decimal(1), "g"),
    "gr": (Decimal(1), "g"),
    "gram": (Decimal(1), "g"),
    "kg": (Decimal(1000), "g"),
    "kilo": (Decimal(1000), "g"),
    "ml": (Decimal(1), "ml"),
    "cl": (Decimal(10), "ml"),
    "l": (Decimal(1000), "ml"),
    "liter": (Decimal(1000), "ml"),
    "litre": (Decimal(1000), "ml"),
}

_SIZE = re.compile(
    r"(?:(?:ca\.?|circa)\s*)?"
    r"(?P<per>(?:los\s+)?per\s+)?"
    r"(?:(?P<count>\d+)\s*x\s*)?"
    r"(?P<amount>\d+(?:[.,]\d+)?)?\s*"
    r"(?P<unit>[a-z]+)"
)

_PIECES = re.compile(r"(?:per\s+)?(?:(?P<count>\d+)\s*)?stuks?")

_PRICE_UNIT: dict[BaseUnit, PriceUnit] = {"g": "kg", "ml": "l"}


@dataclass(frozen=True)
class PackSize:
    """A pack's content: amount grams or millilitres."""

    amount: Decimal
    unit: BaseUnit


def parse_size(text: str | None) -> PackSize | None:
    """Read a weight or volume from an AH sales unit size.

    Grams (g, gr, gram, kg, kilo) and millilitres (ml, cl, l, liter) are read, with a comma
    or a dot as the decimal mark. A multipack such as "6 x 330 ml" is the total content.
    "ca." and "los per" in front are ignored, and "per kg" means 1 kg.

    :param text: The size as AH gives it, or None.
    :return: The content in grams or millilitres; None for pieces ("per stuk", "5 stuks"),
        a zero amount, or text in another form.
    """
    if text is None:
        return None
    match = _SIZE.fullmatch(" ".join(text.lower().split()))
    if match is None or match["unit"] not in _UNITS:
        return None
    if match["amount"] is None and (match["per"] is None or match["count"] is not None):
        return None
    factor, unit = _UNITS[match["unit"]]
    amount = Decimal((match["amount"] or "1").replace(",", ".")) * factor
    if match["count"] is not None:
        amount *= int(match["count"])
    if amount <= 0:
        return None
    return PackSize(amount, unit)


def parse_pieces(text: str | None) -> int | None:
    """Read a piece count from an AH sales unit size.

    :param text: The size as AH gives it, or None.
    :return: The pieces in the pack: "per stuk" is 1, "3 stuks" is 3; None for anything else.
    """
    if text is None:
        return None
    match = _PIECES.fullmatch(" ".join(text.lower().split()))
    if match is None:
        return None
    count = int(match["count"] or 1)
    return count if count > 0 else None


def price_per_unit_cents(item_cents: int, size: PackSize) -> tuple[int, PriceUnit]:
    """Return what a pack costs per kilogram or per litre.

    :param item_cents: The price of one pack.
    :param size: The pack's content; its amount is above 0.
    :return: (cents, "kg" or "l"), the cents rounded half up.
    """
    per_unit = Decimal(item_cents) * 1000 / size.amount
    return int(per_unit.quantize(Decimal(1), rounding=ROUND_HALF_UP)), _PRICE_UNIT[size.unit]
