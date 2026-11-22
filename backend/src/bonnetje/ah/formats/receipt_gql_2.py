"""Receipt format receipt.gql.2: the full posReceiptDetails shape of 2026-11-21.

The detail query asks for every receipt field known to carry data, beyond what receipt.gql.1
asks: the store type, AH's discount total, change, loyalty points earned (promotions),
payments, the VAT per rate and coupons. It never asks for the member id, the Bonus card
number or gift cards. The list query is the same as receipt.gql.1's.

Core fields must be present with the right type, or parse raises AHFormatError. Optional
fields may be missing or unusable: they then become None, 0, "" or an empty list and parse
adds a warning. A null optional field is a normal value (for example no weight on a packaged
product, or no change when paid by card) and gives no warning.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
)

from bonnetje.ah.parse import (
    AHFormatError,
    ParsedDiscount,
    ParsedLine,
    ParsedPayment,
    ParsedPromotion,
    ParsedReceipt,
    ParsedReceiptExtras,
    ParsedVat,
    to_cents,
)

FORMAT_ID = "receipt.gql.2"
PARSER_REV = 1

LIST_QUERY = (
    "query ($offset: Int!, $limit: Int!) {"
    " posReceiptsPage(pagination: {offset: $offset, limit: $limit}) {"
    " pagination { offset limit totalElements }"
    " posReceipts { id dateTime totalAmount { amount }"
    " storeAddress { street houseNumber postalCode city countryCode } }"
    " } }"
)

DETAIL_QUERY = (
    "query ($id: String!) {"
    " posReceiptDetails(id: $id) {"
    " id storeType coupons"
    " products { id quantity name weight { amount unit } price { amount } amount { amount }"
    " deposit { amount } indicators { name discount percentage } }"
    " discounts { type name amount { amount } }"
    " discountTotal { amount }"
    " stamps { quantity amount { amount } }"
    " promotions { name quantity }"
    " payments { method amount { amount } }"
    " vat { total { amount { amount } } levels { percentage amount { amount } } }"
    " total { amount }"
    " change { amount }"
    " address { street houseNumber postalCode city countryCode }"
    " } }"
)


def _require_string(value: Any) -> Any:
    if not isinstance(value, str):
        raise ValueError("expected an ISO 8601 string")
    return value


def _null_as_empty(value: Any) -> Any:
    return [] if value is None else value


class Money(BaseModel):
    """A Money object. AH sends only the amount, in euros."""

    model_config = ConfigDict(extra="ignore")

    amount: StrictFloat


class ListItem(BaseModel):
    """One entry of posReceiptsPage.posReceipts."""

    model_config = ConfigDict(extra="ignore")

    id: StrictStr
    dateTime: Annotated[AwareDatetime, BeforeValidator(_require_string)]
    totalAmount: Money


class Line(BaseModel):
    """One entry of posReceiptDetails.products. The id is the product's hqId."""

    model_config = ConfigDict(extra="ignore")

    id: StrictInt
    quantity: StrictFloat
    amount: Money
    name: Any | None = None
    weight: Any | None = None
    price: Any | None = None
    deposit: Any | None = None
    indicators: Any | None = None


class Discount(BaseModel):
    """One entry of posReceiptDetails.discounts."""

    model_config = ConfigDict(extra="ignore")

    amount: Money
    type: Any | None = None
    name: Any | None = None


class Detail(BaseModel):
    """The posReceiptDetails object.

    products and discounts are null on receipts without any (a voided receipt has neither); a
    null list is read as an empty one.
    """

    model_config = ConfigDict(extra="ignore")

    id: StrictStr
    products: Annotated[list[Line], BeforeValidator(_null_as_empty)]
    total: Money
    discounts: Annotated[list[Discount], BeforeValidator(_null_as_empty)] = []
    address: Any | None = None
    stamps: Any | None = None
    storeType: Any | None = None
    discountTotal: Any | None = None
    change: Any | None = None
    promotions: Any | None = None
    payments: Any | None = None
    vat: Any | None = None


def _validate[M: BaseModel](model: type[M], data: dict[str, Any]) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        path = ".".join(str(part) for part in first["loc"])
        raise AHFormatError(FORMAT_ID, path, first["msg"]) from None


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _money_cents(value: Any) -> int | None:
    """Return the cents of a Money-shaped value, or None if it is not one."""
    if isinstance(value, dict) and _is_number(value.get("amount")):
        return to_cents(value["amount"])
    return None


class _Warnings:
    """Collects warnings about optional fields."""

    def __init__(self) -> None:
        self.items: list[str] = []

    def missing(self, field: str, where: str = "") -> None:
        self.items.append(f"{field} missing{where}")

    def unusable(self, field: str, where: str = "") -> None:
        self.items.append(f"{field} unusable{where}")


def _optional_money(model: BaseModel, field: str, warn: _Warnings, where: str) -> int | None:
    if field not in model.model_fields_set:
        warn.missing(field, where)
        return None
    value = getattr(model, field)
    if value is None:
        return None
    cents = _money_cents(value)
    if cents is None:
        warn.unusable(field, where)
    return cents


def _weight(line: Line, warn: _Warnings, where: str) -> tuple[float | None, str | None]:
    if "weight" not in line.model_fields_set:
        warn.missing("weight", where)
        return None, None
    value = line.weight
    if value is None:
        return None, None
    if (
        isinstance(value, dict)
        and _is_number(value.get("amount"))
        and isinstance(value.get("unit"), str | None)
    ):
        return float(value["amount"]), value.get("unit")
    warn.unusable("weight", where)
    return None, None


def _discount_flag(line: Line, warn: _Warnings, where: str) -> Literal["B", "BB"] | None:
    if "indicators" not in line.model_fields_set:
        warn.missing("indicators", where)
        return None
    value = line.indicators
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(i, dict) for i in value):
        warn.unusable("indicators", where)
        return None
    names = {indicator.get("name") for indicator in value}
    if "bonusBox" in names:
        return "BB"
    if "bonusDiscount" in names:
        return "B"
    return None


def _text(model: BaseModel, field: str, warn: _Warnings, where: str) -> str:
    if field not in model.model_fields_set:
        warn.missing(field, where)
        return ""
    value = getattr(model, field)
    if not isinstance(value, str):
        warn.unusable(field, where)
        return ""
    return value


def _store(detail: Detail, warn: _Warnings) -> str | None:
    if "address" not in detail.model_fields_set:
        warn.missing("address")
        return None
    address = detail.address
    if address is None:
        return None
    if isinstance(address, dict):
        street = address.get("street")
        number = address.get("houseNumber")
        city = address.get("city")
        if isinstance(street, str) and isinstance(city, str) and isinstance(number, str | None):
            return f"{street} {number}, {city}" if number else f"{street}, {city}"
    warn.unusable("address")
    return None


def _stamps(detail: Detail, warn: _Warnings) -> int:
    if "stamps" not in detail.model_fields_set:
        warn.missing("stamps")
        return 0
    stamps = detail.stamps
    if stamps is None:
        return 0
    cents = _money_cents(stamps.get("amount")) if isinstance(stamps, dict) else None
    if cents is None:
        warn.unusable("stamps")
        return 0
    return cents


def _stamps_quantity(detail: Detail) -> int | None:
    """Return how many savings stamps were bought; _stamps already warned about the field."""
    stamps = detail.stamps
    quantity = stamps.get("quantity") if isinstance(stamps, dict) else None
    return quantity if isinstance(quantity, int) and not isinstance(quantity, bool) else None


def _list_field(detail: Detail, field: str, warn: _Warnings) -> list[Any]:
    """Return a list field of the detail; null gives an empty list, anything else a warning."""
    if field not in detail.model_fields_set:
        warn.missing(field)
        return []
    value = getattr(detail, field)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        warn.unusable(field)
        return []
    return value


def _payments(detail: Detail, warn: _Warnings) -> list[ParsedPayment]:
    items = _list_field(detail, "payments", warn)
    payments: list[ParsedPayment] = []
    for item in items:
        cents = _money_cents(item.get("amount"))
        if not isinstance(item.get("method"), str) or cents is None:
            warn.unusable("payments")
            return []
        payments.append(ParsedPayment(method=item["method"], amount_cents=cents))
    return payments


def _promotions(detail: Detail, warn: _Warnings) -> list[ParsedPromotion]:
    items = _list_field(detail, "promotions", warn)
    promotions: list[ParsedPromotion] = []
    for item in items:
        quantity = item.get("quantity")
        if (
            not isinstance(item.get("name"), str)
            or not isinstance(quantity, int)
            or isinstance(quantity, bool)
        ):
            warn.unusable("promotions")
            return []
        promotions.append(ParsedPromotion(name=item["name"], quantity=quantity))
    return promotions


def _vat(detail: Detail, warn: _Warnings) -> tuple[int | None, list[ParsedVat]]:
    """Return the VAT total and the VAT per rate. AH wraps the total twice: total.amount.amount."""
    if "vat" not in detail.model_fields_set:
        warn.missing("vat")
        return None, []
    vat = detail.vat
    if vat is None:
        return None, []
    if not isinstance(vat, dict):
        warn.unusable("vat")
        return None, []
    total = vat.get("total")
    levels = vat.get("levels")
    total_cents = _money_cents(total.get("amount")) if isinstance(total, dict) else None
    if (total is not None and total_cents is None) or not isinstance(levels, list | None):
        warn.unusable("vat")
        return None, []
    rates: list[ParsedVat] = []
    for level in levels or []:
        percentage = level.get("percentage") if isinstance(level, dict) else None
        cents = _money_cents(level.get("amount")) if isinstance(level, dict) else None
        if not isinstance(percentage, int | float) or isinstance(percentage, bool) or cents is None:
            warn.unusable("vat")
            return None, []
        rates.append(ParsedVat(percentage=float(percentage), amount_cents=cents))
    return total_cents, rates


def _store_type(detail: Detail, warn: _Warnings) -> str | None:
    if "storeType" not in detail.model_fields_set:
        warn.missing("storeType")
        return None
    value = detail.storeType
    if value is not None and not isinstance(value, str):
        warn.unusable("storeType")
        return None
    return value


def _extras(detail: Detail, warn: _Warnings) -> ParsedReceiptExtras:
    vat_total, vat = _vat(detail, warn)
    return ParsedReceiptExtras(
        store_type=_store_type(detail, warn),
        ah_discount_total_cents=_optional_money(detail, "discountTotal", warn, ""),
        change_cents=_optional_money(detail, "change", warn, ""),
        vat_total_cents=vat_total,
        stamps_quantity=_stamps_quantity(detail),
        vat=vat,
        payments=_payments(detail, warn),
        promotions=_promotions(detail, warn),
    )


def _line(line_no: int, line: Line, warn: _Warnings) -> ParsedLine:
    where = f" on line {line_no}"
    weight_amount, weight_unit = _weight(line, warn, where)
    return ParsedLine(
        line_no=line_no,
        hq_id=line.id,
        name=_text(line, "name", warn, where),
        quantity=float(line.quantity),
        weight_amount=weight_amount,
        weight_unit=weight_unit,
        unit_price_cents=_optional_money(line, "price", warn, where),
        amount_cents=to_cents(line.amount.amount),
        deposit_cents=_optional_money(line, "deposit", warn, where) or 0,
        discount_flag=_discount_flag(line, warn, where),
    )


def _discount(number: int, discount: Discount, warn: _Warnings) -> ParsedDiscount:
    where = f" on discount {number}"
    return ParsedDiscount(
        type=_text(discount, "type", warn, where),
        name=_text(discount, "name", warn, where),
        amount_cents=to_cents(discount.amount.amount),
    )


def parse(list_item: dict[str, Any], detail: dict[str, Any]) -> tuple[ParsedReceipt, list[str]]:
    """Translate one receipt into the app's structure.

    :param list_item: The receipt's entry from posReceiptsPage.posReceipts.
    :param detail: The posReceiptDetails object.
    :return: The receipt and warnings about optional fields, such as
        "indicators missing on line 3".
    :raises AHFormatError: If a core field is missing or has the wrong type, or the list item
        and the detail are different receipts.
    """
    item = _validate(ListItem, list_item)
    receipt = _validate(Detail, detail)
    if item.id != receipt.id:
        raise AHFormatError(FORMAT_ID, "id", "list item and detail are different receipts")
    warn = _Warnings()
    if "discounts" not in receipt.model_fields_set:
        warn.missing("discounts")
    lines = [_line(number, line, warn) for number, line in enumerate(receipt.products, start=1)]
    discounts = [
        _discount(number, discount, warn)
        for number, discount in enumerate(receipt.discounts, start=1)
    ]
    purchased_at: datetime = item.dateTime
    return (
        ParsedReceipt(
            ah_receipt_id=item.id,
            purchased_at=purchased_at,
            total_cents=to_cents(receipt.total.amount),
            discount_total_cents=sum(discount.amount_cents for discount in discounts),
            store=_store(receipt, warn),
            lines=lines,
            discounts=discounts,
            stamps_cents=_stamps(receipt, warn),
            extras=_extras(receipt, warn),
        ),
        warn.items,
    )
