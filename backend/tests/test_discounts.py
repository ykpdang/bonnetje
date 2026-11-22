"""Tests for spreading receipt discounts over lines."""

from typing import Literal

import pytest
from ah_fixtures import receipt_pair, recorded_receipt_ids

from bonnetje.ah.formats import parse_receipt
from bonnetje.ah.parse import ParsedDiscount, ParsedLine
from bonnetje.sync.discounts import allocate_discounts


def line(amount: int, flag: Literal["B", "BB"] | None = None) -> ParsedLine:
    return ParsedLine(
        line_no=1,
        hq_id=1,
        name="x",
        quantity=1,
        weight_amount=None,
        weight_unit=None,
        unit_price_cents=None,
        amount_cents=amount,
        deposit_cents=0,
        discount_flag=flag,
    )


def discount(kind: str, amount: int) -> ParsedDiscount:
    return ParsedDiscount(type=kind, name="d", amount_cents=amount)


def test_bonus_goes_to_b_lines_only() -> None:
    lines = [line(195, "B"), line(300), line(279, "B")]
    assert allocate_discounts(lines, [discount("BONUS", -48)]) == [-20, 0, -28]


def test_bbox_goes_to_bb_lines() -> None:
    lines = [line(100, "B"), line(200, "BB"), line(300, "BB")]
    assert allocate_discounts(lines, [discount("BBOX", -50)]) == [0, -20, -30]


def test_unknown_type_spreads_over_all() -> None:
    lines = [line(100, "B"), line(300)]
    assert allocate_discounts(lines, [discount("OTHER", -40)]) == [-10, -30]


def test_no_matching_flag_spreads_over_all() -> None:
    lines = [line(100), line(300)]
    assert allocate_discounts(lines, [discount("BONUS", -40)]) == [-10, -30]


def test_zero_and_negative_amounts() -> None:
    lines = [line(0, "B"), line(-50, "B"), line(0, "B")]
    shares = allocate_discounts(lines, [discount("BONUS", -10)])
    assert sum(shares) == -10
    assert allocate_discounts([line(-5), line(-5)], [discount("X", -7)]) == [-4, -3]


def test_rounding_exact() -> None:
    shares = allocate_discounts([line(100)] * 3, [discount("X", -100)])
    assert sum(shares) == -100
    assert max(shares) - min(shares) <= 1


def test_no_discounts_and_no_lines() -> None:
    assert allocate_discounts([line(100)], []) == [0]
    assert allocate_discounts([], [discount("X", -5)]) == []


@pytest.mark.parametrize("receipt_id", recorded_receipt_ids())
def test_recorded_receipts(receipt_id: str) -> None:
    item, detail = receipt_pair(receipt_id)
    receipt, _warnings = parse_receipt("receipt.gql.1", item, detail)
    shares = allocate_discounts(receipt.lines, receipt.discounts)
    assert len(shares) == len(receipt.lines)
    assert sum(shares) == sum(d.amount_cents for d in receipt.discounts)
    if all(d.amount_cents <= 0 for d in receipt.discounts):
        assert all(share <= 0 for share in shares)
