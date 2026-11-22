"""The app's own receipt structure, independent of any AH response format.

Every AH format version translates its responses into these types. The rest of the app only
sees these types, never AH's shape.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

MAX_LINE_CENTS = 100000
MAX_QUANTITY = 1000
MAX_TOTAL_CENTS = 500000


def to_cents(value: float | int | str | None) -> int:
    """Convert a euro amount to whole cents, rounding half away from zero.

    :param value: An amount in euros, or None.
    :return: The amount in cents; None gives 0.
    """
    if value is None:
        return 0
    cents = Decimal(str(value)) * 100
    return int(cents.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class ParsedLine:
    """One product line of a receipt.

    line_no counts from 1 in receipt order. deposit_cents is the deposit for the whole line,
    not per unit, and is paid on top of amount_cents.
    """

    line_no: int
    hq_id: int
    name: str
    quantity: float
    weight_amount: float | None
    weight_unit: str | None
    unit_price_cents: int | None
    amount_cents: int
    deposit_cents: int
    discount_flag: Literal["B", "BB"] | None


@dataclass(frozen=True)
class ParsedDiscount:
    """One receipt-level discount. amount_cents is negative for money taken off."""

    type: str
    name: str
    amount_cents: int


@dataclass(frozen=True)
class ParsedPayment:
    """One way a receipt was paid, such as "PINNEN" or "KOOPZEGELS". No card data."""

    method: str
    amount_cents: int


@dataclass(frozen=True)
class ParsedVat:
    """The VAT paid at one rate. percentage is the rate, for example 9 or 21."""

    percentage: float
    amount_cents: int


@dataclass(frozen=True)
class ParsedPromotion:
    """Loyalty points earned on a receipt, such as eSpaarzegels or Air Miles."""

    name: str
    quantity: int


@dataclass(frozen=True)
class ParsedReceiptExtras:
    """Receipt details beyond the lines and the total.

    ah_discount_total_cents is AH's own discount total, positive for money taken off; it may
    differ from the sum of the discounts. Each value is None, or each list empty, when AH did
    not report it.
    """

    store_type: str | None
    ah_discount_total_cents: int | None
    change_cents: int | None
    vat_total_cents: int | None
    stamps_quantity: int | None
    vat: list[ParsedVat]
    payments: list[ParsedPayment]
    promotions: list[ParsedPromotion]


@dataclass(frozen=True)
class ParsedReceipt:
    """A receipt in the app's own structure.

    discount_total_cents is the sum of the discounts, so it is negative or 0. stamps_cents is
    what was paid for savings stamps (koopzegels); it is part of the total but not a product.
    extras is None for formats that do not fetch those details.
    """

    ah_receipt_id: str
    purchased_at: datetime
    total_cents: int
    discount_total_cents: int
    store: str | None
    lines: list[ParsedLine]
    discounts: list[ParsedDiscount]
    stamps_cents: int = 0
    extras: ParsedReceiptExtras | None = None


@dataclass(frozen=True)
class ParsedOffer:
    """A product's current offer, as AH describes it.

    kind is AH's promotion type: "NATIONAL" (bonus for everyone), "PERSONAL" (a Bonus Premium
    offer for the logged-in member only) or "AHONLINE" (online only). The mechanism fields
    come from the offer's first tier: mechanism is for example "PERCENTAGE", "X_FOR_Y" or
    "WEIGHT"; percentage, price_cents, count, free_count and unit describe it ("2 voor 2.99"
    is count 2 and price_cents 299).
    """

    kind: str | None
    title: str | None
    description: str | None
    theme: str | None
    segment_id: int | None
    mechanism: str | None
    percentage: float | None
    price_cents: int | None
    count: int | None
    free_count: int | None
    unit: str | None

    @property
    def personal(self) -> bool:
        """Tell whether the offer may be for the logged-in member only.

        Only NATIONAL and AHONLINE offers are the same for everyone.
        """
        return self.kind not in ("NATIONAL", "AHONLINE")


@dataclass(frozen=True)
class ParsedProduct:
    """A product in the app's own structure.

    path is the category path from the top level down, as (taxonomy id, name) pairs. It is
    empty when AH gave no usable category.

    The price fields are None for formats that do not fetch prices. was_cents is the regular
    shelf price of one sales unit. now_cents is what one sales unit costs today with the
    offer, if any; multi-buy offers such as "2 voor 2.99" do not lower it. unit_price_cents
    is the regular price per unit_price_unit ("KG" or "LT"). For a product sold by weight the
    sales unit is the weight in sales_unit_size ("los per 500 g"), not one kilogram.
    """

    webshop_id: int
    hq_id: int
    title: str
    brand: str | None
    sales_unit_size: str | None
    path: list[tuple[int, str]]
    was_cents: int | None = None
    now_cents: int | None = None
    unit_price_cents: int | None = None
    unit_price_unit: str | None = None
    offer: ParsedOffer | None = None
    gtin: str | None = None
    nutri_score: str | None = None
    image_url: str | None = None
    orderable: bool | None = None
    availability_label: str | None = None
    private_label: bool | None = None


@dataclass(frozen=True)
class ParsedNutrient:
    """One row of a nutrition table.

    code is AH's GS1 nutrient code, for example "ENER-" (energy), "FAT" or "SALTEQ" (salt);
    name is AH's Dutch name and value its amount with unit, for example "0.4 g" or
    "71 kJ (17 kcal)".
    """

    code: str | None
    name: str
    value: str


@dataclass(frozen=True)
class ParsedNetContent:
    """A net content amount. unit is "g", "kg", "ml", "cl", "l", "piece" or AH's own word."""

    amount: float
    unit: str


@dataclass(frozen=True)
class ParsedDetails:
    """The facts about a product shown on its page. Each is None or empty when AH gave none.

    nutrition_basis is the amount the nutrients are given for, for example "100 g".
    flags are diet and property codes: "organic", "vegan", "vegetarian", "gluten_free",
    "lactose_free", "local" and "frozen". availability is "delisted" when AH no longer sells
    the product, "store_only" when it is sold in stores only, "other" for another label, which
    availability_label then holds. origin lists the countries of origin, then any other
    lines AH gives about the origin.
    """

    nutri_score: str | None = None
    nutrition_basis: str | None = None
    nutrients: tuple[ParsedNutrient, ...] = ()
    ingredients: str | None = None
    allergens_contains: tuple[str, ...] = ()
    allergens_may_contain: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    net_contents: tuple[ParsedNetContent, ...] = ()
    storage: tuple[str, ...] = ()
    origin: tuple[str, ...] = ()
    gtin: str | None = None
    availability: Literal["delisted", "store_only", "other"] | None = None
    availability_label: str | None = None


class AHFormatError(Exception):
    """An AH response does not have the shape or meaning its format version expects."""

    def __init__(self, format_id: str, field_path: str, message: str) -> None:
        super().__init__(f"{format_id or 'receipt'}: {field_path}: {message}")
        self.format_id = format_id
        self.field_path = field_path
        self.message = message


def reconcile(r: ParsedReceipt) -> int:
    """Return how far a receipt is from adding up.

    The total is the line amounts plus the deposits plus the (negative) discounts plus the
    savings stamps.

    :param r: The receipt.
    :return: Total minus that sum, in cents. 0 means it adds up.
    """
    lines = sum(line.amount_cents + line.deposit_cents for line in r.lines)
    discounts = sum(discount.amount_cents for discount in r.discounts)
    return r.total_cents - (lines + discounts + r.stamps_cents)


def check_ranges(r: ParsedReceipt) -> None:
    """Check that amounts and quantities are in a sane range.

    The error's format_id is empty, because this check runs on the app's own structure; the
    caller knows which format the receipt came in.

    :param r: The receipt.
    :raises AHFormatError: If a line amount is 1000 euros or more either way, a quantity is
        1000 or more, or the total is 5000 euros or more.
    """
    for index, line in enumerate(r.lines):
        if abs(line.amount_cents) >= MAX_LINE_CENTS:
            raise AHFormatError("", f"lines.{index}.amount_cents", "line amount out of range")
        if abs(line.quantity) >= MAX_QUANTITY:
            raise AHFormatError("", f"lines.{index}.quantity", "quantity out of range")
    if abs(r.total_cents) >= MAX_TOTAL_CENTS:
        raise AHFormatError("", "total_cents", "total out of range")
