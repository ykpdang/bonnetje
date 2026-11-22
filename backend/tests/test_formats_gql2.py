"""Tests for the receipt.gql.2 and product.gql.2 formats."""

import copy
import json
from typing import Any

import pytest
from ah_fixtures import gql2_products, receipt_pair, recorded_receipt_ids

from bonnetje.ah.formats import (
    CURRENT_PRODUCT_FORMAT,
    CURRENT_RECEIPT_FORMAT,
    PRODUCT_FORMATS,
    RECEIPT_FORMATS,
    parse_product,
    product_parsed_with,
    receipt_gql_1,
)
from bonnetje.ah.formats import product_gql_2 as product_fmt
from bonnetje.ah.formats import receipt_gql_2 as fmt
from bonnetje.ah.parse import AHFormatError, ParsedPayment, ParsedPromotion, ParsedVat, reconcile
from bonnetje.sync.products import product_query

NEW_FIELDS = ("storeType", "discountTotal", "change", "promotions", "payments", "vat")


def test_format_modules_are_registered_and_ask_for_nothing_private() -> None:
    assert (receipt_gql_1.FORMAT_ID, receipt_gql_1.PARSER_REV) == ("receipt.gql.1", 1)
    assert RECEIPT_FORMATS["receipt.gql.1"] is receipt_gql_1
    assert (fmt.FORMAT_ID, fmt.PARSER_REV) == ("receipt.gql.2", 1)
    assert RECEIPT_FORMATS[CURRENT_RECEIPT_FORMAT] is fmt
    assert fmt.LIST_QUERY == receipt_gql_1.LIST_QUERY
    assert "currency" not in receipt_gql_1.LIST_QUERY + receipt_gql_1.DETAIL_QUERY
    assert (product_fmt.FORMAT_ID, product_fmt.PARSER_REV) == ("product.gql.2", 1)
    assert PRODUCT_FORMATS[CURRENT_PRODUCT_FORMAT] is product_fmt
    assert product_parsed_with("product.gql.2") == "product.gql.2@1"


def test_receipt_query_never_asks_for_personal_fields() -> None:
    for name in ("memberId", "bonusCardId", "giftCards"):
        assert name not in fmt.DETAIL_QUERY
    for name in ("payments", "vat", "promotions", "storeType", "discountTotal", "change"):
        assert name in fmt.DETAIL_QUERY


@pytest.mark.parametrize("receipt_id", recorded_receipt_ids())
def test_receipt_parses_like_gql1(receipt_id: str) -> None:
    """The same receipt in both formats gives the same lines, discounts and totals."""
    old, _ = receipt_gql_1.parse(*receipt_pair(receipt_id))
    new, warnings = fmt.parse(*receipt_pair(receipt_id, "gql2"))
    assert warnings == []
    assert (new.lines, new.discounts, new.total_cents, new.stamps_cents) == (
        old.lines,
        old.discounts,
        old.total_cents,
        old.stamps_cents,
    )
    assert reconcile(new) == 0
    assert old.extras is None
    assert new.extras is not None
    assert new.extras.ah_discount_total_cents == -new.discount_total_cents


def test_receipt_extras() -> None:
    receipt, _ = fmt.parse(*receipt_pair("R0003", "gql2"))
    extras = receipt.extras
    assert extras is not None
    assert extras.store_type == "AH_REGULAR"
    assert extras.ah_discount_total_cents == 183
    assert extras.change_cents is None
    assert extras.vat_total_cents == 422
    assert extras.vat == [ParsedVat(9.0, 422)]
    assert extras.payments == [ParsedPayment("KOOPZEGELS", 5200), ParsedPayment("PINNEN", 446)]
    assert ParsedPromotion("MIJN AH MILES", 20) in extras.promotions
    assert extras.stamps_quantity is not None


def test_receipt_two_vat_rates() -> None:
    receipt, _ = fmt.parse(*receipt_pair("R0109", "gql2"))
    assert receipt.extras is not None
    assert [rate.percentage for rate in receipt.extras.vat] == [9.0, 21.0]
    assert sum(rate.amount_cents for rate in receipt.extras.vat) == receipt.extras.vat_total_cents


def test_receipt_core_fields_stay_strict() -> None:
    item, detail = receipt_pair("R0003", "gql2")
    del detail["products"][0]["amount"]
    with pytest.raises(AHFormatError) as info:
        fmt.parse(item, detail)
    assert (info.value.format_id, info.value.field_path) == ("receipt.gql.2", "products.0.amount")


@pytest.mark.parametrize("field", NEW_FIELDS)
def test_receipt_new_field_missing_warns(field: str) -> None:
    item, detail = receipt_pair("R0003", "gql2")
    del detail[field]
    receipt, warnings = fmt.parse(item, detail)
    assert warnings == [f"{field} missing"]
    assert receipt.total_cents == 5646


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("storeType", 5),
        ("discountTotal", "a lot"),
        ("change", []),
        ("promotions", [{"name": "MILES", "quantity": "nine"}]),
        ("payments", [{"method": None, "amount": {"amount": 1.0}}]),
        ("payments", "PINNEN"),
        ("vat", {"total": {"amount": {"amount": 1.0}}, "levels": [{"percentage": "9"}]}),
        ("vat", {"total": 4.22, "levels": []}),
    ],
)
def test_receipt_new_field_unusable_warns(field: str, value: Any) -> None:
    item, detail = receipt_pair("R0003", "gql2")
    detail[field] = value
    receipt, warnings = fmt.parse(item, detail)
    assert warnings == [f"{field} unusable"]
    assert receipt.extras is not None
    assert receipt.lines


def test_receipt_null_new_fields_are_normal() -> None:
    item, detail = receipt_pair("R0003", "gql2")
    for field in NEW_FIELDS:
        detail[field] = None
    receipt, warnings = fmt.parse(item, detail)
    assert warnings == []
    assert receipt.extras is not None
    assert (receipt.extras.payments, receipt.extras.vat, receipt.extras.vat_total_cents) == (
        [],
        [],
        None,
    )


def test_product_query_sends_the_fragment_once() -> None:
    query = product_query("product.gql.2", list(range(1, 26)))
    assert query.count("fragment P on Product") == 1
    assert query.count("...P") == 25
    assert len(query) < 4000


def by_title(fragment: str) -> dict[str, Any]:
    """Return a recorded product whose title contains fragment."""
    return next(raw for raw in gql2_products().values() if fragment in raw["title"])


def by_offer(kind: str) -> dict[str, Any]:
    """Return a recorded product with an offer of this promotion type."""
    return next(
        raw
        for raw in gql2_products().values()
        if ((raw["priceV2"] or {}).get("discount") or {}).get("promotionType") == kind
    )


def test_every_recorded_product_parses_without_warnings() -> None:
    for webshop_id, raw in gql2_products().items():
        parsed, warnings = product_fmt.parse(raw)
        assert warnings == []
        assert parsed.webshop_id == webshop_id
        assert parsed.was_cents is not None
        assert parsed.path or not raw["taxonomyPath"]
        assert parsed.image_url is not None and parsed.image_url.startswith("https://")


def test_product_prices_and_facts() -> None:
    raw = by_offer("NATIONAL")
    parsed, _ = product_fmt.parse(raw)
    price_v2 = raw["priceV2"]
    assert parsed.was_cents == round(price_v2["was"]["amount"] * 100)
    assert parsed.now_cents == round(price_v2["now"]["amount"] * 100)
    assert parsed.offer is not None
    assert parsed.offer.kind == "NATIONAL"
    assert not parsed.offer.personal
    assert parsed.offer.mechanism == price_v2["promotionLabel"]["tiers"][0]["mechanism"]
    assert parsed.gtin == raw["tradeItem"]["gtin"]
    assert parsed.path == [(node["id"], node["name"]) for node in raw["taxonomyPath"]]


def test_unit_price_falls_back_to_price() -> None:
    raw = next(
        raw
        for raw in gql2_products().values()
        if raw["priceV2"]["unitInfo"] is None and raw["price"]["unitInfo"]
    )
    parsed, warnings = product_fmt.parse(raw)
    assert warnings == []
    assert parsed.unit_price_unit == raw["price"]["unitInfo"]["description"]
    assert parsed.unit_price_cents == round(raw["price"]["unitInfo"]["price"]["amount"] * 100)


def test_product_core_fields_stay_strict() -> None:
    raw = copy.deepcopy(by_offer("NATIONAL"))
    raw["hqId"] = "12"
    with pytest.raises(AHFormatError) as info:
        product_fmt.parse(raw)
    assert (info.value.format_id, info.value.field_path) == ("product.gql.2", "hqId")


def test_product_optional_fields_missing_warn() -> None:
    product, warnings = product_fmt.parse({"id": 1, "hqId": 2, "title": "x"})
    assert product.path == []
    assert (product.was_cents, product.offer, product.image_url) == (None, None, None)
    assert warnings == [
        "brand missing",
        "category missing",
        "salesUnitSize missing",
        "taxonomyPath missing",
        "taxonomies missing",
        "priceV2 missing",
        "price missing",
        "availability missing",
        "tradeItem missing",
        "properties missing",
        "icons missing",
        "imagePack missing",
        "privateLabel missing",
    ]


@pytest.mark.parametrize(
    ("field", "value", "warning"),
    [
        ("priceV2", "cheap", "priceV2 unusable"),
        ("taxonomyPath", [{"id": "x"}], "taxonomyPath unusable"),
        ("imagePack", "picture", "imagePack unusable"),
        ("tradeItem", [], "tradeItem unusable"),
        ("availability", {"isOrderable": "yes"}, "availability unusable"),
    ],
)
def test_product_optional_field_unusable_warns(field: str, value: Any, warning: str) -> None:
    raw = copy.deepcopy(by_offer("NATIONAL"))
    raw[field] = value
    parsed, warnings = product_fmt.parse(raw)
    assert warnings == [warning]
    assert parsed.title == raw["title"]


def test_delisted_product_keeps_image_and_prices() -> None:
    """A product AH no longer sells has no category, but still an image, prices and barcode."""
    raw = copy.deepcopy(by_offer("NATIONAL"))
    raw.update(category=None, taxonomyPath=None, taxonomies=None)
    raw["availability"]["availabilityLabel"] = "Uit het assortiment"
    parsed, warnings = product_fmt.parse(raw)
    assert warnings == []
    assert parsed.path == []
    assert parsed.image_url is not None
    assert parsed.was_cents is not None and parsed.gtin is not None
    assert parsed.availability_label == "Uit het assortiment"


def test_taxonomies_used_when_path_unusable() -> None:
    raw = copy.deepcopy(by_offer("NATIONAL"))
    expected = [(node["id"], node["name"]) for node in raw["taxonomyPath"]]
    raw["taxonomyPath"] = "x"
    parsed, warnings = product_fmt.parse(raw)
    assert warnings == ["taxonomyPath unusable"]
    assert parsed.path == expected


def test_personal_offer_is_split_off() -> None:
    raw = by_offer("PERSONAL")
    shared, removed = product_fmt.strip_personal(raw)
    assert removed == {"priceV2": raw["priceV2"], "price": raw["price"]}
    assert shared["priceV2"]["now"] == raw["priceV2"]["was"]
    assert shared["priceV2"]["discount"] is None
    assert shared["priceV2"]["promotionLabel"] is None
    assert shared["priceV2"]["promotionLabels"] == []
    assert shared["price"]["now"] == raw["price"]["was"]
    assert shared["price"]["discount"] is None
    assert raw["priceV2"]["discount"]["promotionType"] == "PERSONAL"
    personal, _ = product_fmt.parse(raw)
    assert personal.offer is not None and personal.offer.personal
    assert personal.now_cents is not None and personal.was_cents is not None
    assert personal.now_cents < personal.was_cents
    everyone, _ = product_fmt.parse(shared)
    assert (everyone.now_cents, everyone.offer) == (everyone.was_cents, None)
    assert everyone.unit_price_cents == personal.unit_price_cents

    assert product_fmt.personal_offer(raw) == (personal.now_cents, personal.offer)


def test_national_offer_is_shared() -> None:
    """A national multi-buy offer also shows in price, with the same segment."""
    raw = by_title("Lipton Ice tea")
    assert raw["price"]["discount"]["segmentId"] == raw["priceV2"]["discount"]["segmentId"]
    shared, removed = product_fmt.strip_personal(raw)
    assert removed is None
    assert shared is raw
    assert product_fmt.personal_offer(raw) is None
    for kind in ("NATIONAL", "AHONLINE"):
        raw = copy.deepcopy(by_offer("NATIONAL"))
        raw["priceV2"]["discount"]["promotionType"] = kind
        raw["price"]["discount"] = None
        assert product_fmt.strip_personal(raw) == (raw, None)
        assert product_fmt.personal_offer(raw) is None


def test_own_discount_next_to_a_national_offer() -> None:
    """A Premium discount shows only in price when priceV2 shows a national offer."""
    raw = by_title("Terra Plantaardige spekjes")
    assert raw["priceV2"]["discount"]["promotionType"] == "NATIONAL"
    shared, removed = product_fmt.strip_personal(raw)
    assert removed is not None
    assert shared["priceV2"] == raw["priceV2"]
    assert shared["price"]["now"] == raw["price"]["was"]
    assert shared["price"]["discount"] is None
    own = product_fmt.personal_offer(raw)
    assert own is not None
    now_cents, offer = own
    assert now_cents == round(raw["price"]["now"]["amount"] * 100)
    assert offer is not None and offer.personal
    assert offer.description == raw["price"]["discount"]["description"]
    everyone, _ = product_fmt.parse(shared)
    assert everyone.offer is not None and everyone.offer.kind == "NATIONAL"


def test_registry_parses_old_products_with_their_own_format() -> None:
    parsed = parse_product("product.gql.1", {"id": 1, "hqId": 2, "title": "x"})
    assert parsed.was_cents is None
    with pytest.raises(KeyError):
        parse_product("product.gql.9", {})


@pytest.mark.parametrize("kind", ["PERSONAL", "BONUSBOX", None])
def test_every_other_offer_type_is_personal(kind: str | None) -> None:
    raw = copy.deepcopy(by_offer("NATIONAL"))
    raw["priceV2"]["discount"]["promotionType"] = kind
    shared, removed = product_fmt.strip_personal(raw)
    assert removed is not None and removed["priceV2"] == raw["priceV2"]
    assert shared["priceV2"]["now"] == raw["priceV2"]["was"]
    own = product_fmt.personal_offer(raw)
    assert own is not None and own[1] is not None
    assert own[1].kind == kind
    everyone, _ = product_fmt.parse(shared)
    assert (everyone.now_cents, everyone.offer) == (everyone.was_cents, None)


def test_shared_raw_keeps_no_personal_offer_details() -> None:
    raw = copy.deepcopy(by_offer("NATIONAL"))
    raw["priceV2"]["discount"].update(promotionType="BONUSBOX", title="Mijn box pick")
    shared, _ = product_fmt.strip_personal(raw)
    text = json.dumps(shared)
    assert "BONUSBOX" not in text and "Mijn box pick" not in text
    assert shared["priceV2"]["discount"] is None
    assert shared["priceV2"]["promotionLabel"] is None
    assert shared["priceV2"]["promotionLabels"] == []
    assert shared["price"]["discount"] is None
    assert raw["priceV2"]["discount"]["promotionType"] == "BONUSBOX"
