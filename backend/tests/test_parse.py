from datetime import datetime, timedelta

import pytest
from ah_fixtures import receipt_pair, recorded_receipt_ids

from bonnetje.ah.formats import parse_receipt
from bonnetje.ah.parse import AHFormatError, ParsedReceipt, check_ranges, reconcile, to_cents

FMT = "receipt.gql.1"


def parsed(receipt_id: str) -> ParsedReceipt:
    receipt, _warnings = parse_receipt(FMT, *receipt_pair(receipt_id))
    return receipt


def test_to_cents_rounds_half_up() -> None:
    assert to_cents(1.005) == 101
    assert to_cents("2.35") == 235
    assert to_cents(None) == 0
    assert to_cents(7) == 700
    assert to_cents(-1.005) == -101


def test_parse_receipt_header() -> None:
    item, _detail = receipt_pair("R0001")
    receipt = parsed("R0001")
    assert receipt.ah_receipt_id == "R0001"
    assert receipt.total_cents == 2563
    assert receipt.stamps_cents == 220
    assert receipt.discount_total_cents == -178
    assert receipt.store == "Teststraat 1, Teststad"
    assert receipt.purchased_at.utcoffset() == timedelta(0)
    assert receipt.purchased_at == datetime.fromisoformat(item["dateTime"])
    assert [line.line_no for line in receipt.lines] == list(range(1, 11))


def test_parse_weighed_line() -> None:
    line = parsed("R0003").lines[1]
    assert line.name == "BROCCOLI"
    assert line.hq_id == 20961
    assert line.weight_amount == 0.758
    assert line.weight_unit == "KG"
    assert isinstance(line.quantity, float)
    assert line.quantity == 1.0
    assert line.unit_price_cents == 298
    assert line.amount_cents == 226


def test_parse_deposit_is_line_total() -> None:
    line = parsed("R0109").lines[0]
    assert line.quantity == 4.0
    assert line.amount_cents == 876
    assert line.deposit_cents == 40
    assert parsed("R0109").lines[1].deposit_cents == 0


@pytest.mark.parametrize(
    ("receipt_id", "line_index", "flag"),
    [
        ("R0003", 2, "BB"),  # bonusBox with discount "BB"
        ("R0127", 4, "BB"),  # bonusBox with discount null
        ("R0005", 3, "B"),  # bonusDiscount with discount "B"
        ("R0126", 6, "B"),  # bonusDiscount with discount null
        ("R0126", 7, None),  # empty indicators
        ("R0002", 6, None),  # indicators null
        ("R0123", 13, None),  # only discountPercentage
    ],
)
def test_parse_discount_flags(receipt_id: str, line_index: int, flag: str | None) -> None:
    assert parsed(receipt_id).lines[line_index].discount_flag == flag


@pytest.mark.parametrize("receipt_id", recorded_receipt_ids())
def test_parse_discounts_negative(receipt_id: str) -> None:
    _item, detail = receipt_pair(receipt_id)
    receipt = parsed(receipt_id)
    expected = [to_cents(d["amount"]["amount"]) for d in detail["discounts"] or []]
    assert [d.amount_cents for d in receipt.discounts] == expected
    assert all(d.amount_cents < 0 for d in receipt.discounts)
    assert receipt.discount_total_cents == sum(expected)


@pytest.mark.parametrize("receipt_id", recorded_receipt_ids())
def test_all_fixtures_reconcile(receipt_id: str) -> None:
    receipt, warnings = parse_receipt(FMT, *receipt_pair(receipt_id))
    assert warnings == []
    difference = reconcile(receipt)
    assert difference == 0, f"{receipt_id} is off by {difference} cents: {receipt}"


def test_parse_negative_amount_line() -> None:
    item, detail = receipt_pair("R0002")
    detail["products"][0]["amount"]["amount"] = -1.99
    receipt, _warnings = parse_receipt(FMT, item, detail)
    assert receipt.lines[0].amount_cents == -199


def test_parse_stamps_null_is_zero_without_warning() -> None:
    item, detail = receipt_pair("R0002")
    detail["stamps"] = None
    receipt, warnings = parse_receipt(FMT, item, detail)
    assert receipt.stamps_cents == 0
    assert warnings == []


def empty_receipt_pair() -> tuple[dict, dict]:
    """Return a list item and detail like AH's EUR 0 receipt with nothing on it."""
    item = {
        "id": "E0001",
        "dateTime": "2026-11-01T10:00:00+01:00",
        "totalAmount": {"amount": 0},
    }
    detail = {
        "id": "E0001",
        "products": None,
        "discounts": None,
        "stamps": None,
        "total": {"amount": 0},
        "address": None,
    }
    return item, detail


def test_parse_receipt_without_products() -> None:
    item, detail = empty_receipt_pair()
    receipt, warnings = parse_receipt(FMT, item, detail)
    assert receipt.lines == []
    assert receipt.discounts == []
    assert receipt.total_cents == 0
    assert receipt.stamps_cents == 0
    assert warnings == []
    assert reconcile(receipt) == 0
    check_ranges(receipt)


def test_parse_products_null_only_for_products_and_discounts() -> None:
    item, detail = empty_receipt_pair()
    detail["total"] = None
    with pytest.raises(AHFormatError):
        parse_receipt(FMT, item, detail)


def test_reconcile_reports_difference() -> None:
    item, detail = receipt_pair("R0002")
    detail["total"]["amount"] += 1
    receipt, _warnings = parse_receipt(FMT, item, detail)
    assert reconcile(receipt) == 100
