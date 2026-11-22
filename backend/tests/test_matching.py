"""Which alternatives in a category are the same kind of product, without the database."""

from dataclasses import dataclass

import pytest

from bonnetje.insights import matching
from bonnetje.insights.matching import (
    GROUPS,
    CategoryWords,
    Matcher,
    needs_similar,
    parse_groups,
    stem,
    title_words,
)


@dataclass(frozen=True)
class P:
    webshop_id: int
    title: str
    brand: str | None = "AH"


def _category(*titles: str | tuple[str, str]) -> list[P]:
    """Number the products from 1; a tuple is (brand, title)."""
    products = []
    for number, entry in enumerate(titles, start=1):
        brand, title = entry if isinstance(entry, tuple) else ("AH", entry)
        products.append(P(number, f"{brand} {title}", brand))
    return products


def _precise(
    products: list[P], mine: int, similar: dict[int, list[int]] | None = None
) -> list[str]:
    matcher = Matcher({1: products}, similar)
    by_id = {product.webshop_id: product for product in products}
    profile = matcher.profile(by_id[mine], 1, products)
    return [p.title for p in products if p.webshop_id != mine and profile.matches(p)]


TOMATOES = _category(
    "Sweet cherry cherrytomaten",  # 1
    "Cherrytomaten",  # 2
    "Biologisch Cherrytomaten",  # 3
    "Tasty Tom trostomaten",  # 4
    "Finest Red Nederlandse trostomaten",  # 5
    "Roma tomaten",  # 6
    "Pomodoro San Marzano tomaten",  # 7
    "Tomaten",  # 8
    "Biologisch Trostomaten",  # 9
    ("Looye", "Honingtomaten"),  # 10
    "Romaatjes",  # 11
    "Vleestomaten",  # 12
)


def test_cherry_tomatoes_keep_only_cherry_tomatoes() -> None:
    assert _precise(TOMATOES, 1) == [
        "AH Cherrytomaten",
        "AH Biologisch Cherrytomaten",
        "Looye Honingtomaten",
    ]


def test_honey_tomatoes_and_cherry_tomatoes_match_through_their_group() -> None:
    assert _precise(TOMATOES, 10) == [
        "AH Sweet cherry cherrytomaten",
        "AH Cherrytomaten",
        "AH Biologisch Cherrytomaten",
    ]
    assert "Looye Honingtomaten" in _precise(TOMATOES, 2)


def test_plain_tomatoes_never_match_a_variety_they_lack() -> None:
    found = _precise(TOMATOES, 8)
    assert "AH Cherrytomaten" not in found
    assert "Looye Honingtomaten" not in found
    assert "AH Trostomaten" not in found  # not in the category
    assert "AH Vleestomaten" in found


MOZZARELLA = _category(
    ("Galbani", "Di latte di bufala maxi"),  # 1
    ("Galbani", "Mozzarella bufala"),  # 2
    "Italiaanse mozzarella di bufala campana",  # 3
    ("Galbani", "Mozzarella maxi"),  # 4
    "Biologisch Buffelmozzarella",  # 5
    "Burrata maxi",  # 6
    "Mozzarella",  # 7
    "Mozzarella light",  # 8
    "Mozzarella light mini",  # 9
    ("Zanetti", "Mozzarella di bufala campana"),  # 10
    "Mozzarella tostikaas plakken",  # 11
    ("Galbani", "Mozzarella mini"),  # 12
)


def test_buffalo_mozzarella_keeps_only_buffalo_mozzarella() -> None:
    assert _precise(MOZZARELLA, 1) == [
        "Galbani Mozzarella bufala",
        "AH Italiaanse mozzarella di bufala campana",
        "AH Biologisch Buffelmozzarella",
        "Zanetti Mozzarella di bufala campana",
    ]


def test_plain_mozzarella_is_generic_but_never_matches_buffalo() -> None:
    found = _precise(MOZZARELLA, 7)
    assert "Galbani Mozzarella maxi" in found
    assert "AH Mozzarella light" in found
    assert not any("bufala" in title.lower() or "buffel" in title.lower() for title in found)


def test_a_diet_word_must_match_but_may_be_added() -> None:
    light = _precise(MOZZARELLA, 8)
    assert light == ["AH Mozzarella light mini"]
    assert "AH Mozzarella light" in _precise(MOZZARELLA, 7)


def test_a_word_only_the_product_has_leaves_it_without_precise_matches() -> None:
    grated = _category(
        "Franse gruyère geraspt",
        "Emmentaler geraspte kaas",
        "Jong belegen geraspte kaas",
        "Mozzarella geraspt",
        "Parmigiano reggiano geraspt",
        "Cheddar geraspte kaas",
    )
    assert _precise(grated, 1) == []


SKYR = _category(
    ("Arla", "Skyr kokos"),  # 1
    ("Arla", "Skyr vanille"),  # 2
    ("Arla", "Skyr aardbei"),  # 3
    "Skyr vanille",  # 4
    "Skyr aardbei",  # 5
    "Skyr naturel",  # 6
    ("Arla", "Skyr coconut 3-pack"),  # 7
)


def test_a_flavour_must_be_shared_and_no_flavour_may_be_added() -> None:
    assert _precise(SKYR, 1) == ["Arla Skyr coconut 3-pack"]
    assert _precise(SKYR, 4) == ["Arla Skyr vanille"]
    assert _precise(SKYR, 6) == []


def test_vegan_and_lactose_free_must_match() -> None:
    milk = _category(
        "Halfvolle melk",
        "Lactosevrije halfvolle melk",
        ("Campina", "Halfvolle melk"),
        "Volle melk",
        "Magere melk",
    )
    assert "AH Halfvolle melk" not in _precise(milk, 2)
    assert "AH Lactosevrije halfvolle melk" in _precise(milk, 1)


def test_brands_are_compared_without_punctuation() -> None:
    oat = _category(
        ("Oatly!", "Haver barista edition"),
        ("Oatly", "Haver edition"),
        ("Alpro", "Haver barista"),
        "Terra haverdrink",
        "Terra haverdrink ongezoet",
        ("Alpro", "Haver original"),
    )
    words = CategoryWords(oat)
    assert words.brand_line("edition", oat[0])


@pytest.mark.parametrize(
    ("mine", "match", "other"),
    [
        ("Taco sauce medium", "Salsa mild", "Guacamole"),
        ("Amsterdamse augurkjes", "Dwarsliggers zoetzuur", "Zilveruitjes"),
        ("Vers geperst sinaasappelsap", "Jus d'orange", "Appelsap"),
    ],
)
def test_equivalence_groups_join_different_words_for_one_thing(
    mine: str, match: str, other: str
) -> None:
    products = _category(mine, match, other, "Rode bieten", "Mixed pickles", "Kappertjes")
    found = _precise(products, 1)
    assert f"AH {match}" in found
    assert f"AH {other}" not in found


MAYO = _category(
    ("Van Wijngaarden's", "Zaanse mayonaise"),  # 1
    ("Van Wijngaarden's", "Zaanse mayonaise 650 ml"),  # 2: the same product, other size
    ("Van Wijngaarden's", "Zaanse halfvolle mayo"),  # 3
    ("Calvé", "Mayonaise"),  # 4
    "Mayonaise",  # 5
    ("Remia", "Mayonaise"),  # 6
    "Mayonaise zacht en romig",  # 7
)


def test_brand_line_words_use_ahs_similar_products_without_other_sizes() -> None:
    assert _precise(MAYO, 1, {1: [2, 4, 3, 5, 6]}) == [
        "Van Wijngaarden's Zaanse halfvolle mayo",
        "Calvé Mayonaise",
        "AH Mayonaise",
    ]


def test_without_ahs_list_a_brand_line_product_has_no_precise_match() -> None:
    matcher = Matcher({1: MAYO})
    profile = matcher.profile(MAYO[0], 1, MAYO)
    assert needs_similar(profile)
    assert not any(profile.matches(other) for other in MAYO[1:])
    assert not needs_similar(Matcher({1: TOMATOES}).profile(TOMATOES[0], 1, TOMATOES))


def test_a_small_category_has_no_distinctive_words() -> None:
    products = _category("Sweet cherry cherrytomaten", "Vleestomaten", "Roma tomaten")
    assert _precise(products, 1) == ["AH Vleestomaten", "AH Roma tomaten"]


def test_titles_are_folded_and_stemmed() -> None:
    assert title_words("AH Crème Fraîche 30%", "AH") == ["creme", "fraiche", "30"]
    assert stem("tomaten") == stem("tomaat") == "tomat"
    assert stem("augurkjes") == stem("augurken")


def test_the_group_file_loads() -> None:
    assert GROUPS.token("honingtomaten") == GROUPS.token("cherry")
    assert GROUPS.token("buffalo") == GROUPS.token("bufala")
    assert GROUPS.kinds[GROUPS.token("light") or ""] == "diet"
    assert GROUPS.phrase_at(["taco", "sau"], 0) is not None


def test_a_word_in_two_groups_is_refused() -> None:
    with pytest.raises(ValueError, match="two groups"):
        parse_groups("[same]\nkaas = cheese\n[variety]\ncheese = fromage\n")
    with pytest.raises(ValueError, match="unknown section"):
        parse_groups("[flavours]\nkaas = cheese\n")
    with pytest.raises(ValueError, match="before the first section"):
        parse_groups("kaas = cheese\n")


def test_a_product_outside_the_category_data_has_no_brand_line_words() -> None:
    gone = P(99, "Hellmann's Zeldzame mayo", "Hellmann's")
    profile = Matcher({1: MAYO}).profile(gone, 1, MAYO)
    assert not needs_similar(profile)
    assert profile.need == frozenset()


def test_an_ah_product_outside_the_category_data_does_not_require_every_word() -> None:
    gone = P(99, "AH Zeldzame mayonaise", "AH")
    profile = Matcher({1: MAYO}).profile(gone, 1, MAYO)
    assert not needs_similar(profile)
    assert any(profile.matches(other) for other in MAYO)


def test_a_small_brand_word_only_one_product_uses_gets_no_precise_matches() -> None:
    cheese = _category(
        ("Stegeman", "Fuet worst"),
        ("Stegeman", "Fuet worst 2-pack"),
        "Kaas jong",
        "Kaas oud",
        "Kaas belegen",
        "Kaas extra oud",
    )
    profile = Matcher({1: cheese}, {1: [3, 4, 5]}).profile(cheese[0], 1, cheese)
    assert not needs_similar(profile)
    assert not any(profile.matches(other) for other in cheese[2:])


def test_attributes_are_worked_out_once_per_product(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real = matching.attributes

    def counting(product: P) -> frozenset[str]:
        calls.append(product.webshop_id)
        return real(product)

    monkeypatch.setattr(matching, "attributes", counting)
    words = CategoryWords(TOMATOES)
    for _ in range(3):
        words.attributes_of(TOMATOES[0])
    assert calls == [1]


def test_the_vegan_icon_counts_as_well_as_the_title() -> None:
    @dataclass(frozen=True)
    class Iconic:
        webshop_id: int
        title: str
        brand: str | None
        icons: frozenset[str] = frozenset()

    words = CategoryWords([])
    assert words.attributes_of(Iconic(1, "AH Hummus", "AH", frozenset({"VEGAN"}))) == {"vegan"}
    assert words.attributes_of(Iconic(2, "AH Vegan hummus", "AH")) == {"vegan"}
    assert words.attributes_of(Iconic(3, "AH Hummus", "AH")) == frozenset()
