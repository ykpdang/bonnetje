"""Pricing lines at current prices, and comparing bases, without the database."""

from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

import pytest

from bonnetje.api import schemas
from bonnetje.insights.alternatives import (
    Bought,
    Current,
    Finder,
    Shelf,
    cheaper_items,
    comparable,
    healthier_items,
    line_now,
    own_price,
    price_on,
    year_factor,
)
from bonnetje.insights.matching import Matcher

SEEN = datetime(2026, 11, 20, tzinfo=UTC)


def _current(**fields: Any) -> Current:
    values: dict[str, Any] = {
        "webshop_id": 1,
        "hq_id": 2,
        "title": "Sap",
        "brand": None,
        "sales_unit_size": "1 l",
        "image_url": None,
        "taxonomy_id": 3,
        "nutri_score": None,
        "shelf_cents": 200,
        "unit_price_cents": 200,
        "unit": "l",
        "seen_at": SEEN,
    }
    values.update(fields)
    return Current(**values)


def _finder(
    candidates: list[Current],
    hidden: set[tuple[int, int]] | None = None,
    similar: dict[int, list[int]] | None = None,
    taxonomy_id: int = 3,
) -> Finder:
    """Return a finder whose category holds the candidates, all sold in stores."""
    shelf = Shelf({taxonomy_id: candidates}, {taxonomy_id: candidates})
    return Finder(
        shelf=shelf,
        matcher=Matcher(shelf.population, similar),
        bought=Bought(set(), set()),
        hidden=hidden or set(),
        names={taxonomy_id: "Sappen"},
    )


def _line(**fields: Any) -> schemas.Line:
    values: dict[str, Any] = {
        "id": 1,
        "receipt_id": 1,
        "user_id": uuid4(),
        "purchased_at": datetime(2026, 6, 1, 12, tzinfo=UTC),
        "hq_id": 2,
        "webshop_id": 1,
        "name": "SAP",
        "title": "Sap",
        "image_url": None,
        "quantity": 2,
        "weight_amount": None,
        "weight_unit": None,
        "unit_price_cents": None,
        "amount_cents": 380,
        "sales_unit_size": "1 l",
        "discount_share_cents": 0,
        "net_cents": 380,
        "deposit_cents": 0,
        "discount_flag": None,
        "category_path": [],
        "group": schemas.LineGroup(key="x", kind="ah", name="x", color=None, rest=False),
        "drill_path": [],
    }
    values.update(fields)
    return schemas.Line(**values)


@pytest.mark.parametrize("then", ["1 l", "1 L", "1000 ml", "1,0 l"])
def test_the_same_pack_written_differently_is_priced_per_item(then: str) -> None:
    assert line_now(_line(sales_unit_size=then), _current()) == (400, "item")


def test_a_changed_pack_is_priced_per_unit_or_not_at_all() -> None:
    assert line_now(_line(sales_unit_size="1,5 l"), _current()) == (600, "l")
    assert line_now(_line(sales_unit_size="per stuk"), _current()) == "size_changed"
    assert (
        line_now(_line(sales_unit_size="1,5 l"), _current(unit=None, unit_price_cents=None))
        == "size_changed"
    )


def test_a_weighed_line_needs_a_price_per_kg() -> None:
    weighed = _line(quantity=1, weight_amount=750.0, weight_unit="GRAM")
    assert line_now(weighed, _current(unit="kg", unit_price_cents=400)) == (300, "kg")
    assert line_now(weighed, _current()) == "no_unit_price"


def test_a_product_without_any_price_is_unpriced() -> None:
    assert line_now(_line(), _current(shelf_cents=None, unit=None, unit_price_cents=None)) == (
        "no_price"
    )


def test_basis_is_per_unit_when_known_else_per_item() -> None:
    assert own_price(_current()) == ("l", 200)
    assert own_price(_current(unit=None, unit_price_cents=None)) == ("item", 200)
    assert own_price(_current(unit=None, unit_price_cents=None, shelf_cents=0)) is None
    assert price_on(_current(unit="kg"), "l") is None
    assert price_on(_current(unit=None, unit_price_cents=None), "l") is None


def test_year_factor_scales_short_histories_only() -> None:
    today = date(2026, 11, 22)
    assert year_factor([], today) == 1
    assert year_factor([_line(purchased_at=datetime(2025, 1, 1, tzinfo=UTC))], today) == 1
    assert year_factor([_line(purchased_at=datetime(2026, 11, 20, 12, tzinfo=UTC))], today) == (
        pytest.approx(365 / 28)
    )


def _piece(size: str | None, cents: int, **fields: Any) -> Current:
    return _current(
        sales_unit_size=size, shelf_cents=cents, unit=None, unit_price_cents=None, **fields
    )


def test_packs_counted_in_pieces_compare_per_piece() -> None:
    three = _piece("3 stuks", 199)
    single = _piece("per stuk", 85)

    assert comparable(three, single, "item", 199, 85) == (pytest.approx(199 / 3), 85, 3)
    assert comparable(single, three, "item", 85, 199) == (85, pytest.approx(199 / 3), 1)


def test_other_packs_compare_only_when_the_size_text_is_the_same() -> None:
    assert comparable(_piece("Tros", 200), _piece("tros", 150), "item", 200, 150) == (200, 150, 1)
    assert comparable(_piece("Tros", 200), _piece("per stuk", 150), "item", 200, 150) is None
    assert comparable(_piece(None, 200), _piece(None, 150), "item", 200, 150) is None


def test_weight_and_volume_prices_are_compared_as_they_are() -> None:
    assert comparable(_current(), _current(), "l", 200, 150) == (200, 150, 1)


def test_a_single_piece_is_not_cheaper_than_a_pack_that_costs_less_per_piece() -> None:
    mine = _piece("3 stuks", 199)
    lines = [
        _line(webshop_id=1, purchased_at=datetime(2026, 6, 1 + day, 12, tzinfo=UTC))
        for day in range(3)
    ]
    cheap_single = _piece("per stuk", 85, webshop_id=9)
    cheap_pack = _piece("6 stuks", 300, webshop_id=8)

    found = cheaper_items({1: lines}, {1: mine}, _finder([cheap_single, cheap_pack]), 1.0)

    assert [alt.product.webshop_id for item in found for alt in item.alternatives] == [8]


def _bought_often(times: int, size: str, net_cents: int) -> list[schemas.Line]:
    return [
        _line(
            webshop_id=1,
            quantity=1,
            sales_unit_size=size,
            amount_cents=net_cents * 2,
            net_cents=net_cents,
            purchased_at=datetime(2026, 1, 1 + day, 12, tzinfo=UTC),
        )
        for day in range(times)
    ]


@pytest.mark.parametrize(
    ("size", "shelf", "per_kg", "times", "alt_per_kg"),
    [("380 g", 891, 2345, 7, 680), ("250 g", 319, 1276, 6, 300)],
)
def test_a_yearly_saving_never_exceeds_the_yearly_spend(
    size: str, shelf: int, per_kg: int, times: int, alt_per_kg: int
) -> None:
    mine = _current(sales_unit_size=size, shelf_cents=shelf, unit_price_cents=per_kg, unit="kg")
    other = _current(
        webshop_id=9,
        sales_unit_size="1 kg",
        shelf_cents=alt_per_kg,
        unit_price_cents=alt_per_kg,
        unit="kg",
    )
    # Bought on offer: what was paid is far below the regular price.
    lines = _bought_often(times, size, net_cents=shelf // 3)

    [item] = cheaper_items({1: lines}, {1: mine}, _finder([other]), 1.0)

    kilos = times * int(size.split()[0]) / 1000
    assert item.yearly_amount == pytest.approx(kilos)
    assert item.yearly_spend_cents == round(kilos * per_kg)
    saving = item.alternatives[0].yearly_saving_cents
    assert saving == round(kilos * (per_kg - alt_per_kg))
    assert saving < item.yearly_spend_cents


def _kg(webshop_id: int, title: str, per_kg: int, **fields: Any) -> Current:
    return _current(
        webshop_id=webshop_id,
        title=title,
        brand="AH",
        sales_unit_size="250 g",
        shelf_cents=per_kg // 4,
        unit_price_cents=per_kg,
        unit="kg",
        **fields,
    )


CHERRY = _kg(1, "AH Sweet cherry cherrytomaten", 1600, nutri_score="B")
TOMATO_SHELF = [
    CHERRY,
    _kg(2, "AH Cherrytomaten", 1200, nutri_score="A"),
    _kg(3, "AH Biologisch Cherrytomaten", 1400),
    _kg(4, "AH Trostomaten", 500, nutri_score="A"),
    _kg(5, "AH Tomaten", 400, nutri_score="A"),
    _kg(6, "AH Vleestomaten", 600),
    _kg(7, "AH Roma tomaten", 700),
]


def _cherry_lines() -> dict[int, list[schemas.Line]]:
    return {1: _bought_often(4, "250 g", net_cents=400)}


def test_precise_matches_come_first_and_the_rest_of_the_category_is_kept() -> None:
    [item] = cheaper_items(_cherry_lines(), {1: CHERRY}, _finder(TOMATO_SHELF), 1.0)

    assert [alt.product.title for alt in item.alternatives] == [
        "AH Cherrytomaten",
        "AH Biologisch Cherrytomaten",
    ]
    # The others are ranked by saving, like the alternatives were before matching.
    assert [alt.product.title for alt in item.others] == [
        "AH Tomaten",
        "AH Trostomaten",
        "AH Vleestomaten",
        "AH Roma tomaten",
    ]
    assert item.others_total == 4
    assert item.category == "Sappen"


def test_the_other_products_are_capped_but_all_counted() -> None:
    shelf = [CHERRY] + [_kg(10 + n, f"AH Tomaten soort {n}", 500 + n) for n in range(12)]
    [item] = cheaper_items(_cherry_lines(), {1: CHERRY}, _finder(shelf), 1.0)
    assert item.alternatives == []
    assert len(item.others) == 10
    assert item.others_total == 12


def test_a_product_without_precise_matches_shows_only_the_others_after_those_with() -> None:
    gruyere = _kg(20, "AH Franse gruyere geraspt", 3000)
    grated = [
        gruyere,
        _kg(21, "AH Emmentaler geraspte kaas", 1500),
        _kg(22, "AH Jong belegen geraspte kaas", 1200),
        _kg(23, "AH Mozzarella geraspt", 1300),
        _kg(24, "AH Parmigiano reggiano geraspt", 2500),
    ]
    finder = Finder(
        shelf=Shelf({3: TOMATO_SHELF, 4: grated}, {3: TOMATO_SHELF, 4: grated}),
        matcher=Matcher({3: TOMATO_SHELF, 4: grated}),
        bought=Bought(set(), set()),
        hidden=set(),
        names={3: "Tomaten", 4: "Geraspte kaas"},
    )
    regular = {
        1: _bought_often(4, "250 g", net_cents=400),
        20: [_line(**{**line.model_dump(), "webshop_id": 20}) for line in _cherry_lines()[1]],
    }
    gruyere_item = replace(gruyere, taxonomy_id=4)

    items = cheaper_items(regular, {1: CHERRY, 20: gruyere_item}, finder, 1.0)

    assert [item.product.webshop_id for item in items] == [1, 20]
    assert items[1].alternatives == []
    assert items[1].others_total == 4
    assert items[1].category == "Geraspte kaas"


def test_a_hidden_suggestion_is_left_out_of_both_lists() -> None:
    finder = _finder(TOMATO_SHELF, hidden={(1, 2), (1, 5), (9, 3)})
    [item] = cheaper_items(_cherry_lines(), {1: CHERRY}, finder, 1.0)

    assert [alt.product.webshop_id for alt in item.alternatives] == [3]
    assert 5 not in [alt.product.webshop_id for alt in item.others]
    assert item.others_total == 3


def test_healthier_alternatives_use_the_same_matching() -> None:
    [item] = healthier_items(_cherry_lines(), {1: CHERRY}, _finder(TOMATO_SHELF), 1.0, 0.1)

    assert [alt.product.title for alt in item.alternatives] == ["AH Cherrytomaten"]
    assert [alt.product.title for alt in item.others] == ["AH Tomaten", "AH Trostomaten"]
