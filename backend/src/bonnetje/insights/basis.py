"""The shelf price of a receipt line on a basis that can be compared over time.

A price per kg or litre compares across pack sizes. Without one, the price per item compares
only between lines of the same pack size, so the basis of an item price includes the size.
"""

from dataclasses import dataclass

from bonnetje.api import schemas
from bonnetje.api.schemas import PriceBasis


@dataclass(frozen=True)
class PricePoint:
    """A line's shelf price on a basis: "kg", "l", or "item:" followed by the pack size."""

    basis: str
    unit: PriceBasis
    cents: int


def price_point(line: schemas.PricedItem) -> PricePoint | None:
    """Return a line's regular price before bonus on a comparable basis.

    :param line: The line.
    :return: The price per kg or litre when known; else, for a line that is not weighed, the
        price per item of its pack size. None without a price above 0.
    """
    per_unit, unit = line.price_per_unit_cents, line.price_unit
    if per_unit is not None and unit is not None:
        return PricePoint(unit, unit, per_unit) if per_unit > 0 else None
    shelf = line.shelf_price_cents
    if line.weight_amount is not None or shelf is None or shelf <= 0:
        return None
    size = (line.sales_unit_size or "").strip().lower()
    return PricePoint(f"item:{size}", "item", shelf)
