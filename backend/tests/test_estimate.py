"""The rules that pick an estimated category or a suggestion from AH's search results."""

import pytest

from bonnetje.ah.search import SearchHit, parse_hits, search_request
from bonnetje.categories.estimate import (
    product_match,
    product_suggestion,
    search_text,
    text_suggestion,
    title_tokens,
    token_set_ratio,
    tokens,
)

SNACKS = [(1, "Snacks"), (2, "Vegetarische snacks")]
JUICE = [(20885, "Fruit, verse sappen"), (9464, "Verse sappen en smoothies")]
FRUIT = [(20885, "Fruit, verse sappen"), (4941, "Bananen")]


def _hit(webshop_id: int, title: str, brand: str | None, path=SNACKS) -> SearchHit:
    return SearchHit(webshop_id=webshop_id, title=title, brand=brand, path=list(path))


def test_tokens_fold_case_accents_and_punctuation() -> None:
    assert tokens("Crème Fraîche & Co. 2-pack") == ["creme", "fraiche", "co", "2", "pack"]
    assert tokens("") == []


def test_title_tokens_drop_a_leading_brand() -> None:
    assert title_tokens("Valess Crispy sticks met chili", "Valess") == [
        "crispy",
        "sticks",
        "met",
        "chili",
    ]
    assert title_tokens("AH Biologisch Bananen", "AH Biologisch") == ["bananen"]
    # A brand that is not at the start stays, and a title of only the brand is kept whole.
    assert title_tokens("Crispy sticks Valess", "Valess") == ["crispy", "sticks", "valess"]
    assert title_tokens("Valess", "Valess") == ["valess"]


def test_token_set_ratio() -> None:
    assert token_set_ratio(["a", "b"], ["b", "a"]) == 1.0
    assert token_set_ratio(["crispy", "sticks"], ["crispy", "sticks", "vega"]) == 1.0
    assert token_set_ratio([], ["a"]) == 0.0
    assert 0 < token_set_ratio(["bananen"], ["banaan"]) < 1


def test_search_text_adds_the_brand_only_when_missing() -> None:
    assert search_text("Valess Crispy sticks", "Valess") == "Valess Crispy sticks"
    assert search_text("Crispy sticks", "Valess") == "Valess Crispy sticks"
    assert search_text("Crispy sticks", None) == "Crispy sticks"


def test_same_brand_similar_title_matches() -> None:
    hits = [
        _hit(444783, "Valess Crispy sticks met chili", "Valess", path=[]),  # the product itself
        _hit(593687, "Valess Vega Crispy sticks met chili 2-pack", "Valess"),
    ]
    match = product_match(444783, "Valess Crispy sticks met chili", "Valess", hits)
    assert match is not None
    assert match.hit.webshop_id == 593687
    assert match.score == 1.0


def test_brand_mismatch_never_matches() -> None:
    hits = [_hit(2, "Garden Gourmet Crispy sticks met chili", "Garden Gourmet")]
    assert product_match(1, "Valess Crispy sticks met chili", "Valess", hits) is None
    assert product_match(1, "Crispy sticks met chili", None, hits) is None


def test_dissimilar_title_does_not_match() -> None:
    hits = [_hit(2, "AH Kaas sticks paprika", "AH"), _hit(3, "AH Kaasschaaf", "AH")]
    # "kaas" is shared, but it is only one of the three words of the longer title.
    assert product_match(1, "AH Kaas", "AH", hits) is None
    hits = [_hit(4, "Bolletje Kaneelsterren", "Bolletje")]
    assert product_match(1, "Bolletje Chocoklokjes", "Bolletje", hits) is None


def test_one_word_title_needs_the_same_word() -> None:
    hits = [_hit(2, "AH Taartvulling kersen", "AH")]
    assert product_match(1, "AH Kersen", "AH", hits) is None
    hits = [_hit(3, "AH Kersen", "AH", path=FRUIT)]
    match = product_match(1, "AH Kersen", "AH", hits)
    assert match is not None
    assert match.hit.webshop_id == 3


def test_hits_without_a_category_or_the_product_itself_are_skipped() -> None:
    hits = [
        _hit(1, "AH Ciabatta", "AH"),
        _hit(2, "AH Ciabatta", "AH", path=[]),
    ]
    assert product_match(1, "AH Ciabatta", "AH", hits) is None


def test_best_score_wins_and_ties_keep_ahs_order() -> None:
    hits = [
        _hit(2, "AH Ciabatta olijf", "AH", path=JUICE),
        _hit(3, "AH Ciabatta", "AH", path=FRUIT),
        _hit(4, "AH Ciabatta", "AH", path=SNACKS),
    ]
    match = product_match(1, "AH Ciabatta", "AH", hits)
    assert match is not None
    assert match.hit.webshop_id == 3


def test_product_suggestion_takes_a_looser_match_of_any_brand() -> None:
    hits = [
        _hit(1, "AH Kersen", "AH", path=[]),  # the product itself, delisted
        _hit(2, "AH Taartvulling kersen", "AH", path=JUICE),
        _hit(3, "Hollandse kersen", "Fruitmasters", path=FRUIT),
    ]
    # Too loose for an estimate, but both qualify as a suggestion; the closer title wins.
    assert product_match(1, "AH Kersen", "AH", hits) is None
    suggestion = product_suggestion(1, "AH Kersen", "AH", hits)
    assert suggestion is not None
    assert suggestion.hit.webshop_id == 3


def test_product_suggestion_prefers_the_same_brand_on_equal_scores() -> None:
    hits = [
        _hit(2, "Merk Groene thee citroen", "Merk", path=JUICE),
        _hit(3, "AH Groene thee citroen", "AH", path=FRUIT),
    ]
    suggestion = product_suggestion(1, "AH Groene thee citroen gember", "AH", hits)
    assert suggestion is not None
    assert suggestion.hit.webshop_id == 3


def test_product_suggestion_accepts_a_spelling_variant_without_a_shared_word() -> None:
    hits = [_hit(2, "AH Aardbei", "AH", path=FRUIT)]
    suggestion = product_suggestion(1, "AH Aardbeien", "AH", hits)
    assert suggestion is not None
    assert 0.8 <= suggestion.score < 1


@pytest.mark.parametrize(
    ("title", "brand", "hit_title", "hit_brand"),
    [
        ("AH Maiskolf", "AH", "AH Maiskolven", "AH"),
        ("AH Abrikoos gedroogd", "AH", "AH Gewelde gedroogde abrikozen", "AH"),
        (
            "Garlan Zuivelspread tomaat & basilicum",
            "Garlan",
            "Garlan Zuivelspread knoflook & kruiden",
            "Garlan",
        ),
        ("Mayoneur Sriracha mayo", "Mayoneur", "Mayoneur Cajun spice mayo", "Mayoneur"),
    ],
)
def test_product_suggestion_real_loose_matches(
    title: str, brand: str, hit_title: str, hit_brand: str
) -> None:
    assert product_suggestion(1, title, brand, [_hit(2, hit_title, hit_brand)]) is not None


def test_product_suggestion_rejects_unrelated_titles() -> None:
    hits = [
        _hit(2, "AH Bakpapier", "AH", path=FRUIT),
        _hit(3, "AH Pitloze witte druiven", "AH", path=FRUIT),
        _hit(5, "AH Rundergehakt", "AH", path=FRUIT),
        _hit(4, "AH Lussendraagtas", "AH", path=[]),
    ]
    assert product_suggestion(1, "AH Lussendraagtas", "AH", hits) is None
    assert product_suggestion(1, "Iets", None, []) is None


def test_suggestion_for_a_receipt_text() -> None:
    hits = [
        _hit(331304, "Maaza Uienchutney", "Maaza", path=JUICE),
        _hit(197393, "AH Uienchutney", "AH", path=FRUIT),
    ]
    # Maaza is not on the receipt and not an AH own brand; the receipt cuts words short.
    suggestion = text_suggestion("AH UIENCHUTN", hits)
    assert suggestion is not None
    assert suggestion.hit.webshop_id == 197393
    assert 0.5 <= suggestion.score < 1


def test_one_receipt_word_needs_a_one_word_title() -> None:
    hits = [
        _hit(618325, "AH Vers geperst sap sinaasappel banaan 3-pk", "AH", path=JUICE),
        _hit(197393, "AH Bananen tros", "AH", path=FRUIT),
    ]
    assert text_suggestion("BANAAN", hits) is None


def test_suggestion_with_several_words() -> None:
    hits = [_hit(9, "AH Ice tea peach koolzuurvrij", "AH", path=JUICE)]
    suggestion = text_suggestion("AH ICE TEA", hits)
    assert suggestion is not None
    assert suggestion.score == 1.0


def test_suggestion_needs_some_similarity() -> None:
    hits = [_hit(5, "AH Theezakjes groen", "AH", path=JUICE)]
    assert text_suggestion("CADEAUKAART", hits) is None
    assert text_suggestion("", hits) is None


def test_suggestion_with_a_brand_on_the_receipt() -> None:
    hits = [
        _hit(7, "Coca-Cola Zero", "Coca-Cola", path=JUICE),
        _hit(8, "AH Vers geperst sap", "AH", path=FRUIT),
    ]
    suggestion = text_suggestion("COCA COLA ZERO", hits)
    assert suggestion is not None
    assert suggestion.hit.webshop_id == 7


def test_search_request_aliases_each_text() -> None:
    query, variables = search_request(["Valess Crispy", 'AH "sap"'])
    assert variables == {"q0": "Valess Crispy", "q1": 'AH "sap"'}
    assert "s0: productSearch(input: {query: $q0, size: 10, page: 0})" in query
    assert "s1: productSearch(input: {query: $q1, size: 10, page: 0})" in query
    assert query.startswith("query ($q0: String!, $q1: String!)")
    assert "taxonomyPath { id name }" in query


def test_parse_hits_keeps_usable_products() -> None:
    value = {
        "products": [
            {
                "id": 593687,
                "title": "Valess Vega Crispy sticks",
                "brand": "Valess",
                "taxonomyPath": [{"id": 1, "name": "Snacks"}],
            },
            {"id": 444783, "title": "Valess Crispy sticks", "brand": None, "taxonomyPath": None},
            {"id": "x", "title": "bad"},
            {"id": 5, "title": "Bad path", "taxonomyPath": [{"id": "x"}]},
            "junk",
        ]
    }
    assert parse_hits(value) == [
        SearchHit(593687, "Valess Vega Crispy sticks", "Valess", [(1, "Snacks")]),
        SearchHit(444783, "Valess Crispy sticks", None, []),
        SearchHit(5, "Bad path", None, []),
    ]


@pytest.mark.parametrize("value", [None, [], {"products": None}, {"products": "x"}])
def test_parse_hits_of_nothing(value: object) -> None:
    assert parse_hits(value) == []
