"""Sorting receipt discounts into kinds, and offer shares, without the database."""

from datetime import date

import pytest
from ah_fixtures import receipt_pair, recorded_receipt_ids

from bonnetje.ah.formats import receipt_gql_2
from bonnetje.insights.offers import offer_share
from bonnetje.insights.savings import classify_discount, previous_year


@pytest.mark.parametrize(
    ("kind", "name", "expected"),
    [
        ("BONUS", "HAK", "bonus"),
        ("BONUS", "ALLEKITKATRE", "bonus"),
        ("BBOX", "ExcJuanita25", "bonus_box"),
        ("BONUS", "BIO PREMIUM", "premium"),
        ("BONUS", "BIOPREMIUMST", "premium"),
        ("BONUS", "TERRAPREMIUM", "premium"),
        ("PREMIUM", "ANYTHING", "premium"),
        ("PERSONAL", "Persoonlijk", "premium"),
        ("200", "MIJN AH MILES", "receipt"),
        ("KRAS", "AA,SPORTWATE", "other"),
        ("35% K", "LAMSBOUTPLAK", "other"),
        ("NEWTYPE", "SOMETHING", "other"),
        ("", "", "other"),
        (" bbox ", "lower case", "bonus_box"),
    ],
)
def test_classify_discount(kind: str, name: str, expected: str) -> None:
    assert classify_discount(kind, name) == expected


def test_recorded_discounts_are_known_except_scratch_cards_and_stickers() -> None:
    """Every discount on the recorded receipts lands in a named kind, or is a known other."""
    found: dict[str, set[str]] = {}
    for receipt_id in recorded_receipt_ids():
        item, detail = receipt_pair(receipt_id, "gql2")
        receipt, _ = receipt_gql_2.parse(item, detail)
        for discount in receipt.discounts:
            found.setdefault(classify_discount(discount.type, discount.name), set()).add(
                discount.type
            )
    assert found["bonus"] == {"BONUS"}
    assert found["premium"] == {"BONUS"}
    assert found["bonus_box"] == {"BBOX"}
    assert found["receipt"] == {"200"}
    assert found["other"] == {"KRAS", "35% K"}


def test_previous_year_keeps_the_days_and_moves_leap_day() -> None:
    assert previous_year(date(2026, 11, 1), date(2026, 11, 30)) == (
        date(2025, 11, 1),
        date(2025, 11, 30),
    )
    assert previous_year(date(2028, 2, 1), date(2028, 2, 29)) == (
        date(2027, 2, 1),
        date(2027, 2, 28),
    )


@pytest.mark.parametrize(
    ("offer", "was", "now", "expected"),
    [
        ({"mechanism": "PERCENTAGE", "percentage": 25.0}, 200, 150, 0.25),
        ({"mechanism": "PERCENTAGE", "percentage": 10.0}, None, None, 0.10),
        ({"mechanism": "X_FOR_Y", "count": 2, "price_cents": 300}, 200, 200, 0.25),
        ({"mechanism": "X_PLUS_Y_FREE", "count": 1, "free_count": 1}, 200, 200, 0.5),
        ({"mechanism": "WEIGHT", "count": 500, "price_cents": 99}, 129, 99, 1 - 99 / 129),
        ({"mechanism": "BUNDLE"}, 200, 200, None),
    ],
)
def test_offer_share(
    offer: dict[str, object], was: int | None, now: int | None, expected: float | None
) -> None:
    assert offer_share(offer, was, now) == (None if expected is None else pytest.approx(expected))
