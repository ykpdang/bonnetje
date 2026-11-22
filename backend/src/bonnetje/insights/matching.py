"""Which alternatives in a product's AH category are the same kind of product.

An alternative in the same lowest AH category is a precise match when all of these hold:

1. When the product's title says vegan (or plant-based) or lactose-free, so does the
   alternative's.
2. When the product has a diet word (light, zero, volkoren), so does the alternative.
3. The alternative has no flavour or variety word that the product lacks, unless that word is
   in more than GROUP_SHARE of the category.
4. The alternative shares at least one of the product's distinctive words, apart from diet
   words and brand-line words. When the product has only brand-line words, the alternative is
   among the first AH_TOP of AH's similar products instead. When it has no distinctive words
   at all, the product is generic and rules 1 to 3 decide.

The words of a title are found like this: the brand is removed from the start, accents are
folded, the text is split on anything that is not a letter or digit, words with digits and
weak words (pack sizes, marketing, origin, filler) are dropped, compound words are split when
they end or start in another word of the category, and words are stemmed (tomaat and tomaten
become tomat). Members of a group in word_groups.txt become the group's token; a member of
several words is found as a phrase.

A word is distinctive when at most DISTINCTIVE_SHARE of the category's products have it, or
it is a group's token and at most GROUP_SHARE have it. A category with fewer than
MIN_CATEGORY products has no distinctive words. A distinctive word is a brand-line word when
only the product's own brand uses it in the category, at least two different products of it
(not one product in other sizes) have it, and that brand has less than HOUSE_SHARE of the
category's products. A word no product of the category has is not distinctive at all, as for a
product the catalogue no longer lists. A brand that dominates the category, such as AH in
most, has no brand-line words: a product of it with a word no other product has (gruyere)
only matches alternatives that share that word, so usually none.

Organic does not have to match, and pack sizes are not compared: prices are compared per kg,
litre or piece already.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Literal, Protocol

DISTINCTIVE_SHARE = 0.5
GROUP_SHARE = 0.6
MIN_CATEGORY = 5
HOUSE_SHARE = 0.5
AH_TOP = 3
GROUPS_FILE = Path(__file__).with_name("word_groups.txt")

type Kind = Literal["diet", "variety", "same"]
KINDS: tuple[Kind, ...] = ("diet", "variety", "same")

# Words that never set a product apart: pack and size words, marketing, origin, filler, and
# words that rules 1 and 2 handle as attributes.
WEAK = frozenset(
    """
    ah x pack multipack voordeel voordeelpak grootverpakking kleinverpakking groot klein stuk
    stuks per los ca circa g kg ml l cl gram liter mini maxi xl xxl large small medium regular
    original originale origineel originele classic classico klassiek lekker extra finest
    excellent premium select selection kwaliteit tradizionali tradizionale
    nederlandse hollandse italiaanse franse griekse spaanse duitse belgische engelse
    amerikaanse mexicaanse thaise japanse turkse hollands italiaans frans grieks spaans
    en met van de het een in op voor of and with the di del della al alla e le la il
    bio biologisch biologische organic eco new nieuw verse vers fresh
    vet fat wit witte naturel natural plain cola
    vegan veganistisch plantaardig plantaardige plant lactosevrij lactosevrije lactosefree
    """.split()
)

VEGAN = re.compile(r"\bvegan|plantaardig|plant.based")
LACTOSE_FREE = re.compile(r"lactosevrij|lactose ?free|zonder lactose")


class Named(Protocol):
    """A product as far as matching needs it."""

    @property
    def webshop_id(self) -> int: ...

    @property
    def title(self) -> str: ...

    @property
    def brand(self) -> str | None: ...


def fold(text: str) -> str:
    """Return text in lower case without accents.

    :param text: Any text.
    :return: The folded text.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def brand_key(brand: str | None) -> str:
    """Return a brand in the form brands are compared in: folded, letters and digits only.

    :param brand: The brand as AH writes it.
    :return: The key; empty without a brand.
    """
    return re.sub(r"[^a-z0-9]", "", fold(brand or ""))


def title_words(title: str, brand: str | None) -> list[str]:
    """Split a title into folded words, without the brand at its start.

    :param title: The title.
    :param brand: The product's brand.
    :return: Every word, also short ones and numbers.
    """
    text = fold(title)
    folded_brand = fold(brand or "").strip()
    if folded_brand and text.startswith(folded_brand):
        text = text[len(folded_brand) :]
    return [word for word in re.split(r"[^a-z0-9]+", text) if word]


def stem(word: str) -> str:
    """Remove one Dutch or English ending, a final vowel and doubled vowels.

    :param word: A folded word.
    :return: The stem; at least three letters remain of a longer word.
    """
    for suffix in ("etjes", "tjes", "jes", "tje", "je", "en", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if len(word) > 4 and word[-1] in "aeio":
        word = word[:-1]
    return re.sub(r"([aeou])\1", r"\1", word)


@dataclass(frozen=True)
class WordGroups:
    """The groups of word_groups.txt.

    words maps a single-word member and its stem to the group's token, phrases maps the stems
    of a member of several words to it, and kinds gives each token its section. split_on holds
    the single-word members of five or more letters, on which compound words are split.
    """

    words: Mapping[str, str]
    phrases: Mapping[tuple[str, ...], str]
    kinds: Mapping[str, Kind]
    split_on: frozenset[str]

    @cached_property
    def longest(self) -> int:
        """The most words in a phrase."""
        return max((len(phrase) for phrase in self.phrases), default=0)

    def phrase_at(self, stems: Sequence[str], at: int) -> tuple[str, int] | None:
        """Find the longest phrase that starts at a word.

        :param stems: The stems of a title's words.
        :param at: The word's position.
        :return: The group's token and the phrase's number of words, or None.
        """
        for size in range(min(self.longest, len(stems) - at), 1, -1):
            token = self.phrases.get(tuple(stems[at : at + size]))
            if token is not None:
                return token, size
        return None

    def token(self, word: str) -> str | None:
        """Return the token of the group a word or its stem belongs to.

        :param word: A folded word.
        :return: The token, or None when the word is in no group.
        """
        return self.words.get(word) or self.words.get(stem(word))


def parse_groups(text: str) -> WordGroups:
    """Read groups in the format of word_groups.txt.

    :param text: The file's text.
    :return: The groups.
    :raises ValueError: When a group is outside a known section or a word is in two groups.
    """
    words: dict[str, str] = {}
    phrases: dict[tuple[str, ...], str] = {}
    kinds: dict[str, Kind] = {}
    split_on: set[str] = set()
    kind: Kind | None = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1].strip()
            kind = next((known for known in KINDS if known == name), None)
            if kind is None:
                raise ValueError(f"line {number}: unknown section {name}")
            continue
        if kind is None:
            raise ValueError(f"line {number}: a group before the first section")
        members = [re.findall(r"[a-z0-9]+", fold(member)) for member in line.split("=")]
        members = [member for member in members if member]
        token = "=" + "_".join(members[0])
        kinds[token] = kind
        for member in members:
            clash = False
            if len(member) == 1:
                word = member[0]
                for key in (word, stem(word)):
                    clash = clash or words.get(key, token) != token
                    words[key] = token
                if len(word) >= 5:
                    split_on.add(word)
            else:
                key = tuple(stem(word) for word in member)
                clash = phrases.get(key, token) != token
                phrases[key] = token
            if clash:
                raise ValueError(f"line {number}: {' '.join(member)} is in two groups")
    return WordGroups(words, phrases, kinds, frozenset(split_on))


GROUPS = parse_groups(GROUPS_FILE.read_text(encoding="utf-8"))


def attributes(product: Named) -> frozenset[str]:
    """Return what rule 1 requires an alternative to share: vegan and lactose-free.

    :param product: The product.
    :return: The attributes its brand and title name. A product that has an icons attribute
        (AH's icon names) is also vegan when it has the VEGAN icon.
    """
    text = fold(f"{product.brand or ''} {product.title}")
    icons = getattr(product, "icons", None)
    found: set[str] = set()
    if VEGAN.search(text) or (isinstance(icons, Collection) and "VEGAN" in icons):
        found.add("vegan")
    if LACTOSE_FREE.search(text):
        found.add("lactose-free")
    return frozenset(found)


def _plain(product: Named) -> frozenset[str]:
    """Return the stems of a title's words without weak words and words with digits."""
    return frozenset(
        stem(word)
        for word in title_words(product.title, product.brand)
        if word not in WEAK and not any(c.isdigit() for c in word)
    )


class CategoryWords:
    """The words of the products of one lowest AH category, and how many products have each.

    :param products: Every product of the category the catalogue knows, also those not sold
        in stores.
    """

    def __init__(self, products: Iterable[Named], groups: WordGroups = GROUPS) -> None:
        self.groups = groups
        listed = list(products)
        split = {item.webshop_id: title_words(item.title, item.brand) for item in listed}
        self.vocabulary = {
            word
            for words in split.values()
            for word in words
            if len(word) >= 4 and not any(c.isdigit() for c in word)
        }
        self.size = len(listed)
        self.brands = {product.webshop_id: brand_key(product.brand) for product in listed}
        self._lines = {
            product.webshop_id: (self.brands[product.webshop_id], _plain(product))
            for product in listed
        }
        self._attributes: dict[int, frozenset[str]] = {}
        self.tokens = {webshop_id: self._tokens(words) for webshop_id, words in split.items()}
        self.counts: Counter[str] = Counter()
        self.users: dict[str, list[int]] = defaultdict(list)
        for webshop_id, tokens in self.tokens.items():
            self.counts.update(tokens)
            for token in tokens:
                self.users[token].append(webshop_id)
        self.brand_counts = Counter(self.brands.values())

    def tokens_of(self, product: Named) -> frozenset[str]:
        """Return a product's tokens: its words after weak words, groups and stemming.

        :param product: Any product; one outside the category is read with its words.
        :return: The tokens.
        """
        found = self.tokens.get(product.webshop_id)
        if found is None:
            found = self._tokens(title_words(product.title, product.brand))
        return found

    def attributes_of(self, product: Named) -> frozenset[str]:
        """Return a product's attributes, worked out once per product.

        :param product: Any product.
        :return: As attributes.
        """
        found = self._attributes.get(product.webshop_id)
        if found is None:
            found = attributes(product)
            self._attributes[product.webshop_id] = found
        return found

    def share(self, token: str) -> float:
        """Return the share of the category's products that have a token.

        :param token: The token.
        :return: From 0 to 1; 1 in an empty category.
        """
        return self.counts[token] / self.size if self.size else 1.0

    def kind(self, token: str) -> Kind | None:
        """Return the section of a group token, or None for a plain word.

        :param token: The token.
        :return: The kind.
        """
        return self.groups.kinds.get(token)

    def distinctive(self, tokens: frozenset[str]) -> frozenset[str]:
        """Return the distinctive tokens among a product's tokens, diet words left out.

        :param tokens: The product's tokens.
        :return: The tokens few enough products of the category have. A token no product of
            the category has is left out: without data it says nothing.
        """
        if self.size < MIN_CATEGORY:
            return frozenset()
        return frozenset(
            token
            for token in tokens
            if self.kind(token) != "diet"
            and self.counts[token] > 0
            and (
                self.share(token) <= DISTINCTIVE_SHARE
                or (self.kind(token) is not None and self.share(token) <= GROUP_SHARE)
            )
        )

    def brand_line(self, token: str, product: Named) -> bool:
        """Tell whether a token is a line name of the product's brand.

        It is when every product of the category with the token has the brand, at least two
        of them are different products (not one product in other sizes), and the brand has
        less than HOUSE_SHARE of the category. A token no product of the category has is not.

        :param token: A distinctive token of the product.
        :param product: The product.
        :return: True for a brand-line word.
        """
        brand = brand_key(product.brand)
        if not brand or self.brand_counts[brand] >= HOUSE_SHARE * self.size:
            return False
        users = self.users.get(token, [])
        if not all(self.brands[webshop_id] == brand for webshop_id in users):
            return False
        return len({self._lines[webshop_id] for webshop_id in users}) >= 2

    def same_product(self, product: Named, other: Named) -> bool:
        """Tell whether two products are one product in other packs.

        They are when their brands are equal and so are the stems of their titles' words,
        leaving out weak words and words with digits. Groups are not applied: augurkjes and
        dwarsliggers of one brand are different products.

        :param product: One product.
        :param other: The other product.
        :return: True when they are the same product.
        """
        return brand_key(product.brand) == brand_key(other.brand) and _plain(product) == _plain(
            other
        )

    def _tokens(self, words: Sequence[str]) -> frozenset[str]:
        stems = [stem(word) for word in words]
        found: set[str] = set()
        at = 0
        while at < len(words):
            phrase = self.groups.phrase_at(stems, at)
            if phrase is not None:
                found.add(phrase[0])
                at += phrase[1]
                continue
            word = words[at]
            at += 1
            if len(word) < 2 or any(c.isdigit() for c in word):
                continue
            for part in self._split(word):
                token = self._token(part)
                if token is not None:
                    found.add(token)
        return frozenset(found)

    def _token(self, word: str) -> str | None:
        if word in WEAK:
            return None
        grouped = self.groups.token(word)
        if grouped is not None:
            return grouped
        stemmed = stem(word)
        return None if stemmed in WEAK else stemmed

    def _splits_on(self, part: str) -> bool:
        return part in self.vocabulary or (len(part) >= 5 and part in self.groups.split_on)

    def _split(self, word: str) -> list[str]:
        """Split a compound word on the longest other word it ends or starts with.

        A word that is itself a group member or weak is kept whole. The end must be at least
        four letters and leave three; the start must be at least four and leave four.
        """
        if word in WEAK or self.groups.token(word) is not None:
            return [word]
        best: tuple[int, list[str]] | None = None
        for at in range(3, len(word) - 3):
            if self._splits_on(word[at:]):
                best = (len(word) - at, [word[:at], word[at:]])
                break
        for at in range(len(word) - 4, 3, -1):
            if self._splits_on(word[:at]):
                if best is None or at > best[0]:
                    best = (at, [word[:at], word[at:]])
                break
        return best[1] if best is not None else [word]


@dataclass(frozen=True)
class Profile:
    """What a product needs from an alternative to be a precise match.

    need holds the distinctive tokens of which an alternative must share one; when it is empty
    and line is true, only the ids in similar match (AH's first similar products); when both
    are empty the product is generic.
    """

    words: CategoryWords
    tokens: frozenset[str]
    attributes: frozenset[str]
    diet: frozenset[str]
    need: frozenset[str]
    line: bool
    similar: frozenset[int]

    def matches(self, other: Named) -> bool:
        """Tell whether an alternative in the category is a precise match.

        :param other: The alternative.
        :return: True when it is.
        """
        if self.attributes - self.words.attributes_of(other):
            return False
        theirs = self.words.tokens_of(other)
        if self.diet - theirs:
            return False
        for token in theirs - self.tokens:
            if self.words.kind(token) == "variety" and self.words.share(token) <= GROUP_SHARE:
                return False
        if self.need:
            return bool(self.need & theirs)
        if self.line:
            return other.webshop_id in self.similar
        return True


class Matcher:
    """Builds the profiles of the products a scope buys.

    :param population: Every product the catalogue knows per lowest category, for the word
        statistics.
    :param similar: AH's similar products per webshop id, most similar first, from the cache.
    """

    def __init__(
        self,
        population: Mapping[int, Sequence[Named]],
        similar: Mapping[int, Sequence[int]] | None = None,
    ) -> None:
        self._population = population
        self._similar = similar or {}
        self._words: dict[int, CategoryWords] = {}
        self._profiles: dict[tuple[int, int], Profile] = {}

    def pending(self, product: Named, profile: Profile) -> bool:
        """Tell whether a product's matches wait for AH's similar products.

        :param product: The product bought.
        :param profile: Its profile.
        :return: True when it needs the list and the worker has not read it yet.
        """
        return needs_similar(profile) and product.webshop_id not in self._similar

    def words(self, taxonomy_id: int) -> CategoryWords:
        """Return the word statistics of a category, built once.

        :param taxonomy_id: The lowest AH category.
        :return: Its statistics.
        """
        found = self._words.get(taxonomy_id)
        if found is None:
            found = CategoryWords(self._population.get(taxonomy_id, ()))
            self._words[taxonomy_id] = found
        return found

    def profile(self, product: Named, taxonomy_id: int, sold: Iterable[Named] = ()) -> Profile:
        """Work out what a product needs from its alternatives, once per product and category.

        :param product: The product bought.
        :param taxonomy_id: Its lowest AH category.
        :param sold: The category's products that can be suggested; AH's similar products are
            taken from them.
        :return: The profile.
        """
        key = (product.webshop_id, taxonomy_id)
        found = self._profiles.get(key)
        if found is None:
            found = self._profile(product, taxonomy_id, sold)
            self._profiles[key] = found
        return found

    def _profile(self, product: Named, taxonomy_id: int, sold: Iterable[Named]) -> Profile:
        words = self.words(taxonomy_id)
        tokens = words.tokens_of(product)
        distinctive = words.distinctive(tokens)
        line = frozenset(token for token in distinctive if words.brand_line(token, product))
        need = distinctive - line
        similar: frozenset[int] = frozenset()
        if not need and line:
            similar = frozenset(self._top_similar(product, words, sold))
        return Profile(
            words=words,
            tokens=tokens,
            attributes=words.attributes_of(product),
            diet=frozenset(token for token in tokens if words.kind(token) == "diet"),
            need=need,
            line=bool(line),
            similar=similar,
        )

    def _top_similar(
        self, product: Named, words: CategoryWords, sold: Iterable[Named]
    ) -> list[int]:
        """Return AH's first AH_TOP similar products in the category, other packs left out."""
        by_id = {other.webshop_id: other for other in sold}
        found: list[int] = []
        for webshop_id in self._similar.get(product.webshop_id, ()):
            other = by_id.get(webshop_id)
            if other is None or webshop_id == product.webshop_id:
                continue
            if words.same_product(product, other):
                continue
            found.append(webshop_id)
            if len(found) == AH_TOP:
                break
        return found


def needs_similar(profile: Profile) -> bool:
    """Tell whether a product's matches depend on AH's similar products.

    :param profile: The product's profile.
    :return: True when its only distinctive words are brand-line words.
    """
    return profile.line and not profile.need
