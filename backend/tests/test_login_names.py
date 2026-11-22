import pytest

from bonnetje.login_names import normalize_name, normalize_optional


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("Isabel", "isabel"),
        ("ISABEL", "isabel"),
        ("  isabel ", "isabel"),
        ("Isabel@Example.COM", "isabel@example.com"),
        # Full-width letters are the same letters after NFKC.
        ("ｉｓａｂｅｌ", "isabel"),
        ("Straße@example.com", "strasse@example.com"),
        # A precomposed and a combining accent are the same letter.
        ("Amélie", "amélie"),
    ],
)
def test_names_that_differ_only_in_case_or_encoding_are_equal(typed: str, stored: str) -> None:
    assert normalize_name(typed) == stored


def test_dotted_capital_i_is_not_a_plain_i() -> None:
    # Postgres' lower() turns "İ" into "i"; Python's case folding keeps the dot.
    assert normalize_name("İsabel") == "i̇sabel"
    assert normalize_name("İsabel") != normalize_name("isabel")
    assert normalize_name("İSABEL") == normalize_name("i̇sabel")


def test_normalising_twice_changes_nothing() -> None:
    for name in ("İsabel", "Straße", "ｉｓａｂｅｌ", "ﬁnn"):
        assert normalize_name(normalize_name(name)) == normalize_name(name)


def test_missing_name_stays_missing() -> None:
    assert normalize_optional(None) is None
    assert normalize_optional("A") == "a"
