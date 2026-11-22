"""Reading AH's product search pages for the catalogue crawl."""

import json
from pathlib import Path
from typing import Any

import pytest

from bonnetje.ah.catalogue import (
    PAGE_SIZE,
    catalogue_query,
    parse_page,
    search_query,
    title_words,
)
from bonnetje.ah.parse import AHFormatError

FIXTURE = Path(__file__).parent / "fixtures" / "ah" / "gql2" / "catalogue_search.json"


def _recorded() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["data"]["s"]


def test_query_filters_by_category_and_pages() -> None:
    query = catalogue_query(6401, 3)
    assert f"productSearch(input: {{taxonomyId: 6401, size: {PAGE_SIZE}, page: 3}})" in query
    assert "page { totalElements totalPages }" in query
    # Only prices that are the same for everyone are asked for.
    assert "now" not in query
    assert "discount" not in query


def test_search_query_filters_by_category_and_text() -> None:
    query, variables = search_query(6409, "Grand' Italia", 2)
    assert (
        f"productSearch(input: {{taxonomyId: 6409, size: {PAGE_SIZE}, page: 2, query: $q}})"
        in query
    )
    assert variables == {"q": "Grand' Italia"}


def test_title_words_leave_out_short_words_and_numbers() -> None:
    assert title_words("AH Tomaten-soep 2 x 570 ml") == {"tomaten", "soep"}


def test_reads_a_recorded_page() -> None:
    page = parse_page(_recorded())

    assert page.total == 1140
    by_id = {item.webshop_id: item for item in page.items}
    rucola = by_id[111767]
    assert rucola.hq_id == 555634
    assert rucola.title == "AH Rucola"
    assert rucola.brand == "AH"
    assert rucola.unit_price_unit == "kg"
    assert rucola.shelf_cents is not None and rucola.unit_price_cents is not None
    assert rucola.nutri_score == "A"
    assert rucola.path[-1] == (1525, "Sla")
    assert rucola.image_url is not None and rucola.image_url.startswith("https://static.ah.nl/")
    cucumber = by_id[54074]
    assert (cucumber.unit_price_cents, cucumber.unit_price_unit) == (None, None)
    assert cucumber.shelf_cents == 85
    assert by_id[615295].hq_id is None
    assert by_id[216290].unit_price_unit == "l"


def _product(**fields: Any) -> dict[str, Any]:
    product: dict[str, Any] = {
        "id": 1,
        "hqId": 2,
        "title": "Melk",
        "brand": "AH",
        "salesUnitSize": "1 l",
        "isDeactivated": False,
        "icons": ["NUTRISCORE_B"],
        "taxonomyPath": [{"id": 10, "name": "Zuivel"}, {"id": 11, "name": "Melk"}],
        "priceV2": {
            "was": {"amount": 1.19},
            "unitInfo": {"description": "LT", "price": {"amount": 1.19}},
        },
        "price": None,
        "availability": {"isOrderable": True, "availabilityLabel": None},
        "imagePack": [
            {"angle": "ANGLE_2D1", "medium": {"url": "https://img/2"}},
            {"angle": "HERO", "medium": {"url": "https://img/hero"}},
        ],
    }
    product.update(fields)
    return product


def _page(*products: Any, total: int = 1) -> dict[str, Any]:
    return {"page": {"totalElements": total, "totalPages": 1}, "products": list(products)}


def test_regular_price_and_unit_price_come_from_price_when_price_v2_has_none() -> None:
    [item] = parse_page(
        _page(
            _product(
                priceV2={"was": None, "unitInfo": None},
                price={
                    "was": {"amount": 1.29},
                    "unitInfo": {"description": "KG", "price": {"amount": 2.58}},
                },
            )
        )
    ).items
    assert (item.shelf_cents, item.unit_price_cents, item.unit_price_unit) == (129, 258, "kg")


def test_hero_image_nutri_score_and_availability() -> None:
    [item] = parse_page(
        _page(
            _product(
                availability={"isOrderable": False, "availabilityLabel": "Alleen in de winkel"}
            )
        )
    ).items
    assert item.image_url == "https://img/hero"
    assert item.nutri_score == "B"
    assert (item.orderable, item.availability_label) == (False, "Alleen in de winkel")


def test_unknown_values_are_left_out() -> None:
    [item] = parse_page(
        _page(
            _product(
                icons=["NUTRISCORE_X", "VEGAN"],
                priceV2={
                    "was": {"amount": 1.0},
                    "unitInfo": {"description": "STUK", "price": {"amount": 1.0}},
                },
                taxonomyPath=[{"id": "x"}],
                imagePack=None,
                availability=None,
                brand=7,
            )
        )
    ).items
    assert item.nutri_score is None
    assert (item.unit_price_cents, item.unit_price_unit) == (None, None)
    assert item.path == []
    assert item.image_url is None
    assert (item.orderable, item.availability_label) == (None, None)
    assert item.brand is None


def test_deactivated_and_unusable_products_are_skipped() -> None:
    page = parse_page(
        _page(
            _product(id=1),
            _product(id=2, isDeactivated=True),
            _product(id=True),
            _product(id=4, title=None),
            "junk",
            total=5,
        )
    )
    assert [item.webshop_id for item in page.items] == [1]
    assert page.total == 5


@pytest.mark.parametrize(
    "value",
    [
        None,
        {},
        {"products": []},
        {"page": {"totalElements": "x"}, "products": []},
        {"page": {"totalElements": 1}},
    ],
)
def test_a_page_without_its_total_or_products_is_a_format_error(value: Any) -> None:
    with pytest.raises(AHFormatError):
        parse_page(value)
