"""Parsing AH sales unit sizes and pricing per kilogram or litre."""

from decimal import Decimal

import pytest

from bonnetje.sizes import BaseUnit, PackSize, parse_pieces, parse_size, price_per_unit_cents


@pytest.mark.parametrize(
    ("text", "amount", "unit"),
    [
        ("500 g", "500", "g"),
        ("80 g", "80", "g"),
        ("1 kg", "1000", "g"),
        ("1,5 kg", "1500", "g"),
        ("2.5 kg", "2500", "g"),
        ("250 gram", "250", "g"),
        ("200 gr", "200", "g"),
        ("1 kilo", "1000", "g"),
        ("330 ml", "330", "ml"),
        ("25 cl", "250", "ml"),
        ("1 l", "1000", "ml"),
        ("1,5 l", "1500", "ml"),
        ("0,58 l", "580", "ml"),
        ("0,75 l", "750", "ml"),
        ("0,25 l", "250", "ml"),
        ("1 liter", "1000", "ml"),
        ("6 x 330 ml", "1980", "ml"),
        ("4 x 125 g", "500", "g"),
        ("6x0,33 l", "1980", "ml"),
        ("2 x 1,5 l", "3000", "ml"),
        ("ca. 450 g", "450", "g"),
        ("ca. 755 g", "755", "g"),
        ("ca 1 kg", "1000", "g"),
        ("circa 300 g", "300", "g"),
        ("los per 500 g", "500", "g"),
        ("per 100 g", "100", "g"),
        ("per kg", "1000", "g"),
        ("los per kg", "1000", "g"),
        ("per kilo", "1000", "g"),
        ("per liter", "1000", "ml"),
        ("ca. 500 g", "500", "g"),
        ("500g", "500", "g"),
        ("  1,5  L ", "1500", "ml"),
        ("500 G", "500", "g"),
    ],
)
def test_parses_weights_and_volumes(text: str, amount: str, unit: BaseUnit) -> None:
    assert parse_size(text) == PackSize(Decimal(amount), unit)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "   ",
        "per stuk",
        "per bos",
        "per bak",
        "los per stuk",
        "kg",
        "ca. kg",
        "per x kg",
        "5 stuks",
        "2 stuks",
        "10 stuks",
        "6 rollen",
        "20 zakjes",
        "0 g",
        "0 x 330 ml",
        "6 x 0 ml",
        "500",
        "g",
        "1,5,0 l",
        "500 g extra",
        "4 x 2 x 125 g",
        "eenheid",
    ],
)
def test_other_sizes_are_none(text: str | None) -> None:
    assert parse_size(text) is None


def test_price_per_kg_from_grams() -> None:
    assert price_per_unit_cents(199, PackSize(Decimal(500), "g")) == (398, "kg")


def test_price_per_litre_from_millilitres() -> None:
    assert price_per_unit_cents(599, PackSize(Decimal(1980), "ml")) == (303, "l")


def test_price_per_unit_rounds_half_up() -> None:
    # 125 / 250 g = 500 per kg exactly; 1 / 400 g = 2.5 per kg, rounded up to 3.
    assert price_per_unit_cents(125, PackSize(Decimal(250), "g")) == (500, "kg")
    assert price_per_unit_cents(1, PackSize(Decimal(400), "g")) == (3, "kg")


@pytest.mark.parametrize(
    ("text", "pieces"),
    [
        ("per stuk", 1),
        ("1 stuk", 1),
        ("3 stuks", 3),
        ("10 Stuks", 10),
        ("Tros", None),
        ("500 g", None),
        (None, None),
    ],
)
def test_parse_pieces(text: str | None, pieces: int | None) -> None:
    assert parse_pieces(text) == pieces
