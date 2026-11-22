"""Reading the product page facts from stored product.gql.2 objects."""

import copy
from typing import Any

import pytest
from ah_fixtures import gql2_products, load_ah_fixture

from bonnetje.ah.formats import product_gql_2 as fmt
from bonnetje.ah.parse import ParsedDetails, ParsedNetContent, ParsedNutrient


def _example(name: str) -> dict[str, Any]:
    return copy.deepcopy(load_ah_fixture("gql2/product_examples.json")[name])


def test_packaged_jar() -> None:
    details = fmt.details(_example("packaged-jar-216290"))
    assert details == ParsedDetails(
        nutri_score="A",
        nutrition_basis="100 g",
        nutrients=(
            ParsedNutrient("ENER-", "Energie", "71 kJ (17 kcal)"),
            ParsedNutrient("FAT", "Vet", "0.4 g"),
            ParsedNutrient("FASAT", "waarvan verzadigd", "0 g"),
            ParsedNutrient("CHOAVL", "Koolhydraten", "1.1 g"),
            ParsedNutrient("SUGAR-", "waarvan suikers", "0.9 g"),
            ParsedNutrient("FIBTG", "Voedingsvezel", "1.5 g"),
            ParsedNutrient("PRO-", "Eiwitten", "1.5 g"),
            ParsedNutrient("SALTEQ", "Zout", "0.25 g"),
        ),
        ingredients="augurk, water, azijn, MOSTERDZAAD, zout, zoetstof: sacharine, aroma,"
        " kleurstof: riboflavine (vitamine B).",
        allergens_contains=("Mosterd",),
        flags=("vegan", "gluten_free", "lactose_free"),
        net_contents=(ParsedNetContent(580.0, "ml"),),
        storage=("Na opening gekoeld bewaren, beperkt houdbaar",),
        gtin="08711271110887",
    )


def test_fresh_produce_origin_and_pieces() -> None:
    details = fmt.details(_example("per-piece-629727"))
    assert details.origin == ("Marokko", "Spanje")
    assert details.net_contents == (ParsedNetContent(1.0, "piece"),)
    assert details.allergens_contains == ()
    assert details.storage == ("Bewaren: buiten de koelkast.",)
    # Vitamins come after the main nutrients, in AH's order.
    assert [n.code for n in details.nutrients][-4:] == ["FOL", "VITB6-", "VITC-", "VITE-"]
    assert details.nutrients[-1] == ParsedNutrient("VITE-", "Vitamine E", "3.1 mg")


def test_organic_local_and_class_line_dropped() -> None:
    details = fmt.details(_example("per-piece-premium-discount-466127"))
    assert details.flags == ("organic", "vegan", "gluten_free", "lactose_free", "local")
    assert details.origin == ("Spanje", "Nederland")
    assert details.net_contents == (ParsedNetContent(400.0, "g"),)


def test_store_only_without_nutrients() -> None:
    details = fmt.details(_example("weighed-loose-210154"))
    assert details.availability == "store_only"
    assert details.availability_label is None
    assert details.nutrients == ()
    assert details.nutrition_basis is None
    assert details.ingredients is None
    assert details.flags == ("vegan", "gluten_free", "lactose_free", "local")


def test_excluded_diets_are_not_flags() -> None:
    details = fmt.details(_example("bonus-and-deposit-crate-2708"))
    assert details.flags == ("lactose_free",)
    assert details.nutri_score is None
    assert details.nutrition_basis == "100 ml"
    assert details.allergens_contains == ("Gerst", "Glutenbevattende Granen")
    assert details.net_contents == (ParsedNetContent(30.0, "cl"),)


def test_kcal_first_and_upper_case_ingredient_label() -> None:
    details = fmt.details(_example("deposit-drink-567970"))
    assert details.nutrients[0] == ParsedNutrient("ENER-", "Energie", "0 kcal (1 kJ)")
    assert details.ingredients is not None
    assert details.ingredients.startswith("Koolzuurhoudend natuurlijk mineraalwater")
    assert details.flags == ("vegan", "gluten_free", "lactose_free")


def test_virtual_bundle_has_no_facts() -> None:
    assert fmt.details(_example("virtual-bundle-624161")) == ParsedDetails()


def test_delisted_uses_the_100_ml_table() -> None:
    details = fmt.details(gql2_products()[568319])
    assert details.availability == "delisted"
    assert details.nutrition_basis == "100 ml"
    assert details.nutrients[0] == ParsedNutrient("ENER-", "Energie", "10 kcal (42 kJ)")
    assert details.nutri_score == "D"


def test_deactivated_is_delisted_and_other_labels_pass_through() -> None:
    raw = _example("packaged-jar-216290")
    raw["isDeactivated"] = True
    assert fmt.details(raw).availability == "delisted"
    raw = _example("packaged-jar-216290")
    raw["availability"]["availabilityLabel"] = "Tijdelijk uitverkocht"
    details = fmt.details(raw)
    assert (details.availability, details.availability_label) == ("other", "Tijdelijk uitverkocht")


def test_picks_the_100_g_table_over_a_portion() -> None:
    raw = _example("packaged-jar-216290")
    table = raw["tradeItem"]["nutritions"][0]
    portion = {**copy.deepcopy(table), "basisQuantity": "30.0 Gram"}
    portion["nutrients"] = [{"type": "FAT", "name": "Vet", "value": "0.1 g", "dailyValue": None}]
    raw["tradeItem"]["nutritions"] = [portion, table]
    details = fmt.details(raw)
    assert details.nutrition_basis == "100 g"
    assert details.nutrients[1] == ParsedNutrient("FAT", "Vet", "0.4 g")


@pytest.mark.parametrize(
    "broken",
    [
        {"tradeItem": "x"},
        {"tradeItem": {"nutritions": "x", "ingredients": 5, "contents": [], "storage": 1}},
        {"tradeItem": {"nutritions": [{"nutrients": [{"name": 1}, "x"]}]}},
        {"properties": "x", "icons": {"a": 1}, "availability": []},
        {"tradeItem": {"contents": {"netContents": ["veel", 5, "2.0"]}}},
    ],
)
def test_unusable_fields_give_no_facts(broken: dict[str, Any]) -> None:
    raw = {"id": 1, "hqId": 2, "title": "X", **broken}
    details = fmt.details(raw)
    assert details.nutrients == ()
    assert details.net_contents == ()
    assert details.flags == ()


@pytest.mark.parametrize("product", gql2_products().values(), ids=lambda p: str(p["id"]))
def test_every_recorded_product_reads(product: dict[str, Any]) -> None:
    details = fmt.details(product)
    assert details.gtin
    assert all(n.name and n.value for n in details.nutrients)


@pytest.mark.parametrize(
    ("basis", "expected"),
    [
        ("100.0 Gram", True),
        ("100 g", True),
        ("100", True),
        ("100,0 ml", True),
        ("1 Portie", False),
        ("250.0 Gram", False),
        (None, False),
        ("", False),
    ],
)
def test_the_per_100_table_is_found_by_its_amount(basis: Any, expected: bool) -> None:
    assert fmt._per_hundred(basis) is expected
