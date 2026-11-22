"""The rules that take a category from AH's search results.

Titles are compared as sets of words: lower case, without accents, split on anything that is
not a letter or digit. The brand at the start of a title is left out, so a shared brand does
not make two titles look alike.

A product without a category gets an estimated category from a search hit when:

- the hit is another product and has a category;
- the hit has the same brand (compared as words), and the product has a brand;
- the token-set ratio of the two titles is at least PRODUCT_MIN_SCORE;
- the words both titles share are at least half the words of the longer title, so one shared
  word ("kaas") does not tie a short title to a long one ("kaas sticks paprika");
- a title of one word only matches the same one word, since "kersen" is also in
  "taartvulling kersen".

A product without a category that gets no estimate gets a suggestion instead, which the user
may choose but which never counts by itself, from a search hit when the hit is another product
with a category, of any brand, and the token-set ratio of the two titles (each without its
own brand) is at least PRODUCT_SUGGESTION_MIN_SCORE with a shared word, or at least
PRODUCT_SUGGESTION_NO_WORD_SCORE without one (a spelling variant, as "aardbei" and
"aardbeien"). Among equal scores the hit whose words are most alike in order wins, then a
hit of the same brand.

A receipt text gets a suggestion from a search hit when the hit has a category, its brand is
on the receipt, is an AH own brand or is missing (receipt products AH cannot resolve are store
items, so other brands are rarely meant), the token-set ratio of the receipt text and the
title, both without the hit's brand, is at least SUGGESTION_MIN_SCORE, and a receipt text of
one word meets a title of one word (receipt words are often cut short, as in "UIENCHUTN").

The token-set ratio compares the shared words with each title's full set of words and keeps
the best of three similarity ratios (see token_set_ratio); a title whose words all appear in
the other scores 1. When several hits qualify, the highest score wins, then the hit whose
words are most alike in order, then the hit AH ranked first.
"""

import re
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from bonnetje.ah.search import SearchHit

PRODUCT_MIN_SCORE = 0.9
PRODUCT_SUGGESTION_MIN_SCORE = 0.55
PRODUCT_SUGGESTION_NO_WORD_SCORE = 0.65
SUGGESTION_MIN_SCORE = 0.5
OWN_BRAND_WORD = "ah"
_SPLIT = re.compile(r"[^0-9a-z]+")


@dataclass(frozen=True)
class Match:
    """A search hit whose category is taken, with the token-set ratio of the titles (0 to 1)."""

    hit: SearchHit
    score: float


def tokens(text: str) -> list[str]:
    """Split a text into lower-case words without accents.

    :param text: Any text.
    :return: The words in order.
    """
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return [word for word in _SPLIT.split(plain) if word]


def title_tokens(title: str, brand: str | None) -> list[str]:
    """Return the words of a title without the brand it starts with.

    :param title: The product title.
    :param brand: The product brand, if any.
    :return: The words; all words of the title when it is only the brand or does not start
        with it.
    """
    words = tokens(title)
    brand_words = tokens(brand or "")
    if brand_words and words[: len(brand_words)] == brand_words and len(words) > len(brand_words):
        return words[len(brand_words) :]
    return words


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def token_set_ratio(a: Collection[str], b: Collection[str]) -> float:
    """Return how alike two word sets are, from 0 to 1.

    With the shared words sorted as s, and s followed by each side's other words sorted as
    sa and sb, it is the best similarity ratio (difflib) of s with sa, s with sb and sa with
    sb. A set contained in the other scores 1.

    :param a: The words of one text.
    :param b: The words of the other.
    :return: The ratio; 0 when either is empty.
    """
    set_a, set_b = set(a), set(b)
    if not set_a or not set_b:
        return 0.0
    shared = " ".join(sorted(set_a & set_b))
    with_a = " ".join(sorted(set_a & set_b) + sorted(set_a - set_b))
    with_b = " ".join(sorted(set_a & set_b) + sorted(set_b - set_a))
    return max(_ratio(shared, with_a), _ratio(shared, with_b), _ratio(with_a, with_b))


def _order_ratio(a: Collection[str], b: Collection[str]) -> float:
    return _ratio(" ".join(sorted(a)), " ".join(sorted(b)))


def search_text(title: str, brand: str | None) -> str:
    """Return the text to search for a product: its title, with the brand first if missing.

    :param title: The product title.
    :param brand: The product brand, if any.
    :return: The search text.
    """
    brand_words = tokens(brand or "")
    if brand and tokens(title)[: len(brand_words)] != brand_words:
        return f"{brand} {title}"
    return title


def _best(scored: list[tuple[float, float, int, SearchHit]]) -> Match | None:
    if not scored:
        return None
    score, _, _, hit = max(scored, key=lambda item: (item[0], item[1], -item[2]))
    return Match(hit, score)


def product_match(
    webshop_id: int, title: str, brand: str | None, hits: Sequence[SearchHit]
) -> Match | None:
    """Pick the hit whose category a product without one gets, by the rules above.

    :param webshop_id: The product, which is never its own match.
    :param title: Its title.
    :param brand: Its brand; without one nothing matches.
    :param hits: AH's search results, in AH's order.
    :return: The match, or None.
    """
    brand_words = tokens(brand or "")
    if not brand_words:
        return None
    own = set(title_tokens(title, brand))
    scored = []
    for rank, hit in enumerate(hits):
        if hit.webshop_id == webshop_id or not hit.path or tokens(hit.brand or "") != brand_words:
            continue
        other = set(title_tokens(hit.title, hit.brand))
        score = token_set_ratio(own, other)
        covered = 2 * len(own & other) >= max(len(own), len(other))
        one_word = min(len(own), len(other)) < 2 and own != other
        if score >= PRODUCT_MIN_SCORE and covered and not one_word:
            scored.append((score, _order_ratio(own, other), rank, hit))
    return _best(scored)


def product_suggestion(
    webshop_id: int, title: str, brand: str | None, hits: Sequence[SearchHit]
) -> Match | None:
    """Pick the hit whose category is suggested for a product without one, by the rules above.

    :param webshop_id: The product, which is never its own match.
    :param title: Its title.
    :param brand: Its brand, if any.
    :param hits: AH's search results, in AH's order.
    :return: The match, or None.
    """
    own = set(title_tokens(title, brand))
    brand_words = tokens(brand or "")
    scored = []
    for rank, hit in enumerate(hits):
        if hit.webshop_id == webshop_id or not hit.path:
            continue
        other = set(title_tokens(hit.title, hit.brand))
        score = token_set_ratio(own, other)
        least = PRODUCT_SUGGESTION_MIN_SCORE if own & other else PRODUCT_SUGGESTION_NO_WORD_SCORE
        if score >= least:
            same_brand = bool(brand_words) and tokens(hit.brand or "") == brand_words
            scored.append((score, _order_ratio(own, other), same_brand, rank, hit))
    if not scored:
        return None
    score, _, _, _, hit = max(scored, key=lambda item: (item[0], item[1], item[2], -item[3]))
    return Match(hit, score)


def text_suggestion(text: str, hits: Sequence[SearchHit]) -> Match | None:
    """Pick the hit whose category is suggested for a receipt text, by the rules above.

    :param text: The receipt text, for example "AH VERSE SAP".
    :param hits: AH's search results for it, in AH's order.
    :return: The match, or None.
    """
    words = tokens(text)
    scored = []
    for rank, hit in enumerate(hits):
        brand_words = tokens(hit.brand or "")
        own_brand = brand_words[:1] == [OWN_BRAND_WORD]
        if not hit.path or not (set(brand_words) <= set(words) or own_brand):
            continue
        wanted = [word for word in words if word not in brand_words]
        other = title_tokens(hit.title, hit.brand)
        score = token_set_ratio(wanted, other)
        if len(set(wanted)) == 1 and len(set(other)) > 1:
            continue
        if score >= SUGGESTION_MIN_SCORE:
            scored.append((score, _order_ratio(wanted, other), rank, hit))
    return _best(scored)
