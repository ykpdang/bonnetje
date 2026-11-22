"""The regular price of a receipt line, and its price per kilogram or litre.

AH gives each line an amount: what the line cost before bonus. It gives a price only for
lines of more than one item, where it is the price per item, and for weighed lines, where it
is the price per kg. A single packaged item has no price; its amount is its price.

A product's sales unit size says what one sales unit is: a pack ("500 g") or, for a product
sold by weight, the weight its shelf price is for ("los per 500 g").
"""

from decimal import ROUND_HALF_UP, Decimal

from bonnetje.sizes import PriceUnit, parse_size, price_per_unit_cents

_KG_PER_UNIT = {
    "KG": Decimal(1),
    "KILO": Decimal(1),
    "KILOGRAM": Decimal(1),
    "G": Decimal("0.001"),
    "GR": Decimal("0.001"),
    "GRAM": Decimal("0.001"),
}


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _kg_per_unit(weight_unit: str | None) -> Decimal | None:
    return None if weight_unit is None else _KG_PER_UNIT.get(weight_unit.strip().upper())


def price_per_kg_cents(
    amount_cents: int, weight_amount: float | None, weight_unit: str | None
) -> int | None:
    """Return the price per kilogram of a weighed line from its amount and weight.

    :param amount_cents: What the line cost.
    :param weight_amount: The weight, in weight_unit.
    :param weight_unit: "KG", or a gram unit such as "GRAM".
    :return: The price per kg in cents, rounded half up; None when the line is not
        weighed, its unit is unknown or its weight is 0.
    """
    per_unit = _kg_per_unit(weight_unit)
    if weight_amount is None or per_unit is None or weight_amount == 0:
        return None
    return _round(Decimal(amount_cents) / (Decimal(str(weight_amount)) * per_unit))


def shelf_price_cents(
    quantity: float,
    weight_amount: float | None,
    weight_unit: str | None,
    unit_price_cents: int | None,
    amount_cents: int,
) -> int | None:
    """Return a line's regular price before bonus.

    That is the price per kg for a weighed line: AH's price when the weight is in kg, else
    the amount divided by the weight. For other lines it is the price per item: AH's price,
    else the amount divided by the quantity.

    :param quantity: The number of items.
    :param weight_amount: The weight of a weighed line, else None.
    :param weight_unit: The unit of the weight.
    :param unit_price_cents: AH's price, or None.
    :param amount_cents: What the line cost before bonus.
    :return: The price in cents, rounded half up; None when it cannot be told.
    """
    if weight_amount is not None:
        if unit_price_cents is not None and _kg_per_unit(weight_unit) == 1:
            return unit_price_cents
        return price_per_kg_cents(amount_cents, weight_amount, weight_unit)
    if unit_price_cents is not None:
        return unit_price_cents
    if quantity > 0:
        return _round(Decimal(amount_cents) / Decimal(str(quantity)))
    return None


def price_per_unit(
    shelf_cents: int | None, weight_amount: float | None, sales_unit_size: str | None
) -> tuple[int, PriceUnit] | None:
    """Return a line's regular price per kilogram or per litre.

    :param shelf_cents: The line's shelf price, from shelf_price_cents.
    :param weight_amount: The weight of a weighed line, else None.
    :param sales_unit_size: The product's size when the line was bought.
    :return: (cents, "kg" or "l"): the shelf price of a weighed line, or the shelf price
        divided by the pack's weight or volume; None without a shelf price, or for a pack
        whose size is no weight or volume.
    """
    if shelf_cents is None:
        return None
    if weight_amount is not None:
        return shelf_cents, "kg"
    size = parse_size(sales_unit_size)
    return None if size is None else price_per_unit_cents(shelf_cents, size)


def units_bought(
    quantity: float,
    weight_amount: float | None,
    weight_unit: str | None,
    sales_unit_size: str | None,
) -> tuple[Decimal, PriceUnit] | None:
    """Return how many kilograms or litres a line bought, matching price_per_unit.

    :param quantity: The number of items.
    :param weight_amount: The weight of a weighed line, else None.
    :param weight_unit: The unit of the weight.
    :param sales_unit_size: The product's size when the line was bought.
    :return: (amount, "kg" or "l"): the weight of a weighed line, or the quantity times the
        pack's weight or volume; None for a weight in an unknown unit, or for a pack whose
        size is no weight or volume.
    """
    if weight_amount is not None:
        per_unit = _kg_per_unit(weight_unit)
        return None if per_unit is None else (Decimal(str(weight_amount)) * per_unit, "kg")
    size = parse_size(sales_unit_size)
    if size is None:
        return None
    return Decimal(str(quantity)) * size.amount / 1000, "kg" if size.unit == "g" else "l"


def price_per_size(
    shelf_cents: int | None, weight_amount: float | None, sales_unit_size: str | None
) -> int | None:
    """Return a line's regular price for one sales unit.

    :param shelf_cents: The line's shelf price, from shelf_price_cents.
    :param weight_amount: The weight of a weighed line, else None.
    :param sales_unit_size: The product's size when the line was bought.
    :return: The shelf price of a counted line, whose item is one sales unit; for a weighed
        line, its price per kg times the size in kg ("los per 500 g" gives half), rounded
        half up. None without a shelf price, or for a weighed line whose size is no weight.
    """
    if shelf_cents is None:
        return None
    if weight_amount is None:
        return shelf_cents
    size = parse_size(sales_unit_size)
    if size is None or size.unit != "g":
        return None
    return _round(Decimal(shelf_cents) * size.amount / 1000)
