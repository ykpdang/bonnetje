"""Shelf prices and prices per kilogram or litre of receipt lines."""

from decimal import Decimal

from bonnetje.prices import (
    price_per_kg_cents,
    price_per_size,
    price_per_unit,
    shelf_price_cents,
    units_bought,
)


def test_single_item_without_unit_price_uses_amount() -> None:
    assert shelf_price_cents(1.0, None, None, None, 235) == 235


def test_counted_items_use_unit_price() -> None:
    assert shelf_price_cents(2.0, None, None, 279, 558) == 279


def test_counted_items_without_unit_price_divide_amount() -> None:
    # 499 / 3 = 166.33, rounded to 166.
    assert shelf_price_cents(3.0, None, None, None, 499) == 166
    assert shelf_price_cents(2.0, None, None, None, 299) == 150


def test_no_quantity_has_no_shelf_price() -> None:
    assert shelf_price_cents(0.0, None, None, None, 100) is None


def test_weighed_line_uses_ah_price_per_kg() -> None:
    # Broccoli: 0.758 kg at 2.98 per kg costs 2.26.
    assert shelf_price_cents(1.0, 0.758, "KG", 298, 226) == 298


def test_weighed_line_without_price_divides_amount_by_weight() -> None:
    assert shelf_price_cents(1.0, 0.512, "KG", None, 384) == 750
    assert shelf_price_cents(1.0, 250.0, "GRAM", None, 400) == 1600


def test_weighed_line_in_grams_ignores_unit_price() -> None:
    # Only a price next to a weight in kg is known to be per kg.
    assert shelf_price_cents(1.0, 250.0, "GRAM", 1, 400) == 1600


def test_weighed_line_with_unknown_unit_has_no_shelf_price() -> None:
    assert shelf_price_cents(1.0, 2.0, "STUK", 298, 596) is None


def test_price_per_kg_of_weighed_line() -> None:
    assert price_per_kg_cents(384, 0.512, "KG") == 750
    assert price_per_kg_cents(400, 250.0, "gram") == 1600
    assert price_per_kg_cents(400, 0.0, "KG") is None
    assert price_per_kg_cents(400, None, None) is None


def test_price_per_unit_of_weighed_line_is_its_shelf_price() -> None:
    assert price_per_unit(298, 0.758, "per stuk") == (298, "kg")


def test_price_per_unit_from_pack_size() -> None:
    assert price_per_unit(199, None, "500 g") == (398, "kg")
    assert price_per_unit(599, None, "6 x 330 ml") == (303, "l")


def test_no_price_per_unit_without_a_weight_or_volume() -> None:
    assert price_per_unit(129, None, "per stuk") is None
    assert price_per_unit(129, None, None) is None
    assert price_per_unit(None, None, "500 g") is None


def test_price_per_size_of_a_pack_is_its_shelf_price() -> None:
    assert price_per_size(199, None, "500 g") == 199
    assert price_per_size(129, None, "per stuk") == 129
    assert price_per_size(129, None, None) == 129


def test_price_per_size_of_weighed_line_converts_per_kg() -> None:
    # Broccoli sold "los per 500 g" at 3.78 per kg costs 1.89 per 500 g.
    assert price_per_size(378, 0.799, "los per 500 g") == 189
    assert price_per_size(378, 0.799, "per kg") == 378
    assert price_per_size(1999, 0.2, "per 100 g") == 200


def test_price_per_size_of_weighed_line_needs_a_weight_size() -> None:
    assert price_per_size(378, 0.799, "per stuk") is None
    assert price_per_size(378, 0.799, None) is None
    assert price_per_size(378, 0.799, "1 l") is None
    assert price_per_size(None, 0.799, "per kg") is None


def test_units_bought_of_weighed_line_is_its_weight_in_kg() -> None:
    assert units_bought(1, 0.758, "KG", "per stuk") == (Decimal("0.758"), "kg")
    assert units_bought(1, 250, "GRAM", None) == (Decimal("0.250"), "kg")
    assert units_bought(1, 0.5, "STUKS", None) is None


def test_units_bought_of_packs_multiplies_their_size() -> None:
    assert units_bought(2, None, None, "400 g") == (Decimal("0.8"), "kg")
    assert units_bought(1, None, None, "6 x 330 ml") == (Decimal("1.98"), "l")
    assert units_bought(3, None, None, "per stuk") is None
