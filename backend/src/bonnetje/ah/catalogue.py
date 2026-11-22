"""AH's product search by category, for crawling AH's whole range.

productSearch(input: {taxonomyId, size, page}) lists the products of an AH category and every
category below it, in a stable order, PAGE_SIZE per page. page.totalElements counts them all,
but AH never reports more than RESULT_CAP, so a category that reaches it must be crawled
through its child categories. A page of 1000 products loses priceV2 and availability; 500
still works, so PAGE_SIZE stays well below that. AH can also refuse a page with "Subgraph
errors redacted" whatever fields are asked for: category 6409 does so for every page of
PAGE_SIZE that starts at product 3000 or later, and in pages of 1000 already from product 1000.

A search text can be added next to taxonomyId; AH then lists only the products of the category
that match every word of it ("AH soep" finds fewer than "AH" or "soep" alone). A category that
is too large to page through can so be read in parts, one search text at a time.

AH has no query that lists its top-level categories, so TOP_CATEGORIES names them (checked
on 2026-11-22); top levels found in stored category paths are crawled too.

Only fields that are the same for every member are asked for: the regular price (was) and
the regular price per kg or litre. A member's own offers show up in now and discount, which
are left out.
"""

import re
from dataclasses import dataclass
from typing import Any, Literal

from bonnetje.ah.parse import AHFormatError, to_cents

FORMAT_ID = "catalogue.gql.1"
PAGE_SIZE = 250
# A page AH refuses is asked again as this many smaller pages covering the same products.
SPLIT = 5
RESULT_CAP = 10000
# Some categories refuse every page that starts at this product or later.
REACH = 3000
TOP_CATEGORIES = (
    6401,  # Groente, aardappelen
    20885,  # Fruit, verse sappen
    1301,  # Maaltijden, salades
    9344,  # Vlees
    1651,  # Vis
    20128,  # Vegetarisch, vegan en plantaardig
    5481,  # Vleeswaren
    1192,  # Kaas
    1730,  # Zuivel, eieren
    1355,  # Bakkerij
    4246,  # Glutenvrij
    20824,  # Borrel, chips, snacks
    1796,  # Pasta, rijst, wereldkeuken
    6409,  # Soepen, sauzen, kruiden, olie
    20129,  # Koek, snoep, chocolade
    6405,  # Ontbijtgranen, beleg
    2457,  # Tussendoortjes
    5881,  # Diepvries
    1043,  # Koffie, thee
    20130,  # Frisdrank, sappen, water
    6406,  # Bier, wijn, aperitieven
    1045,  # Drogisterij
    11717,  # Gezondheid en sport
    1165,  # Huishouden
    18521,  # Baby en kind
    18519,  # Huisdier
    1057,  # Koken, tafelen, vrije tijd
    20603,  # AH Voordeelshop
)
FIELDS = (
    "page { totalElements totalPages }"
    " products { id hqId title brand salesUnitSize isDeactivated icons"
    " taxonomyPath { id name }"
    " priceV2 { was { amount } unitInfo { description price { amount } } }"
    " price { was { amount } unitInfo { description price { amount } } }"
    " availability { isOrderable availabilityLabel }"
    " imagePack { angle medium { url } } }"
)
UNITS: dict[str, Literal["kg", "l"]] = {"KG": "kg", "LT": "l"}
NUTRI_SCORES = frozenset("ABCDE")
NUTRI_PREFIX = "NUTRISCORE_"


@dataclass(frozen=True)
class CatalogueItem:
    """One product of a search page.

    shelf_cents is the regular price of one sales unit and unit_price_cents the regular price
    per unit_price_unit. path is the category path, top level first.
    """

    webshop_id: int
    hq_id: int | None
    title: str
    brand: str | None
    sales_unit_size: str | None
    shelf_cents: int | None
    unit_price_cents: int | None
    unit_price_unit: Literal["kg", "l"] | None
    nutri_score: str | None
    path: list[tuple[int, str]]
    image_url: str | None
    orderable: bool | None
    availability_label: str | None


@dataclass(frozen=True)
class CataloguePage:
    """A search page: total is how many products the category has, as AH counts them.

    ids holds the ids of all products AH listed, also those left out of items; None means
    those of items.
    """

    total: int
    items: list[CatalogueItem]
    count: int | None = None
    ids: frozenset[int] | None = None

    @property
    def listed(self) -> int:
        """How many products AH listed on the page, before unusable ones were left out."""
        return len(self.items) if self.count is None else self.count

    @property
    def listed_ids(self) -> frozenset[int]:
        """The ids of the products AH listed on the page."""
        return frozenset(item.webshop_id for item in self.items) if self.ids is None else self.ids


def catalogue_query(taxonomy_id: int, page: int, size: int | None = None) -> str:
    """Build the query for one page of a category.

    :param taxonomy_id: The AH category.
    :param page: The page, from 0, counted in pages of size products.
    :param size: Products per page; defaults to PAGE_SIZE.
    :return: The query text; the result is aliased s.
    """
    return (
        f"query {{ s: productSearch(input: {{taxonomyId: {taxonomy_id},"
        f" size: {PAGE_SIZE if size is None else size}, page: {page}}}) {{ {FIELDS} }} }}"
    )


def search_query(
    taxonomy_id: int, search: str, page: int, size: int | None = None
) -> tuple[str, dict[str, Any]]:
    """Build the query for one page of the products of a category that match a search text.

    :param taxonomy_id: The AH category.
    :param search: The search text; AH lists the products that match all its words.
    :param page: The page, from 0, counted in pages of size products.
    :param size: Products per page; defaults to PAGE_SIZE.
    :return: The query text, whose result is aliased s, and its variables.
    """
    text = (
        f"query ($q: String!) {{ s: productSearch(input: {{taxonomyId: {taxonomy_id},"
        f" size: {PAGE_SIZE if size is None else size}, page: {page}, query: $q}})"
        f" {{ {FIELDS} }} }}"
    )
    return text, {"q": search}


def title_words(title: str) -> set[str]:
    """Return the words of a product title that can narrow a search, in lower case.

    Words shorter than three letters and numbers are left out.

    :param title: The title.
    :return: The words.
    """
    words = re.split(r"[^\w]+", title.lower())
    return {word for word in words if len(word) >= 3 and not word.isdigit()}


def children_query(taxonomy_id: int) -> str:
    """Build the query that shows a category's child categories.

    AH lists a category's children on its products, so one product of the category is asked
    for, with all its categories.

    :param taxonomy_id: The AH category.
    :return: The query text; the result is aliased s.
    """
    return (
        f"query {{ s: productSearch(input: {{taxonomyId: {taxonomy_id}, size: 1, page: 0}})"
        " { products { taxonomies { id children } } } }"
    )


def parse_children(value: Any, taxonomy_id: int) -> list[int] | None:
    """Read a category's child categories from a children_query result.

    :param value: The result as AH sent it.
    :param taxonomy_id: The category.
    :return: Its children, or None when no product listed the category among its categories.
    """
    products = value.get("products") if isinstance(value, dict) else None
    for product in products if isinstance(products, list) else []:
        nodes = product.get("taxonomies") if isinstance(product, dict) else None
        for node in nodes if isinstance(nodes, list) else []:
            if isinstance(node, dict) and node.get("id") == taxonomy_id:
                children = node.get("children")
                return [child for child in children or [] if _is_int(child)]
    return None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _cents(money: Any) -> int | None:
    amount = money.get("amount") if isinstance(money, dict) else None
    if isinstance(amount, int | float) and not isinstance(amount, bool):
        return to_cents(amount)
    return None


def _prices(item: dict[str, Any]) -> tuple[int | None, int | None, Literal["kg", "l"] | None]:
    """Return the regular price and the price per kg or litre, from priceV2 or else price.

    priceV2 drops its unit price during some offers; price keeps it.
    """
    shelf: int | None = None
    unit_cents: int | None = None
    unit: Literal["kg", "l"] | None = None
    for name in ("priceV2", "price"):
        price = item.get(name)
        if not isinstance(price, dict):
            continue
        if shelf is None:
            shelf = _cents(price.get("was"))
        info = price.get("unitInfo")
        if unit is None and isinstance(info, dict):
            found = UNITS.get(info.get("description") or "")
            cents = _cents(info.get("price"))
            if found is not None and cents is not None:
                unit_cents, unit = cents, found
    return shelf, unit_cents, unit


def _nutri_score(icons: Any) -> str | None:
    for icon in icons if isinstance(icons, list) else []:
        if isinstance(icon, str) and icon.startswith(NUTRI_PREFIX):
            letter = icon.removeprefix(NUTRI_PREFIX)
            return letter if letter in NUTRI_SCORES else None
    return None


def _path(nodes: Any) -> list[tuple[int, str]]:
    if not isinstance(nodes, list):
        return []
    path = [
        (node["id"], node["name"])
        for node in nodes
        if isinstance(node, dict) and _is_int(node.get("id")) and isinstance(node.get("name"), str)
    ]
    return path if len(path) == len(nodes) else []


def _image(pack: Any) -> str | None:
    """Return the medium picture of the HERO angle, else of the first angle."""
    angles = [angle for angle in pack if isinstance(angle, dict)] if isinstance(pack, list) else []
    if not angles:
        return None
    hero = next((angle for angle in angles if angle.get("angle") == "HERO"), angles[0])
    medium = hero.get("medium")
    return _text(medium.get("url")) if isinstance(medium, dict) else None


def _item(item: dict[str, Any]) -> CatalogueItem:
    shelf, unit_cents, unit = _prices(item)
    availability = item.get("availability")
    availability = availability if isinstance(availability, dict) else {}
    orderable = availability.get("isOrderable")
    hq_id = item.get("hqId")
    return CatalogueItem(
        webshop_id=item["id"],
        hq_id=hq_id if _is_int(hq_id) else None,
        title=item["title"],
        brand=_text(item.get("brand")),
        sales_unit_size=_text(item.get("salesUnitSize")),
        shelf_cents=shelf,
        unit_price_cents=unit_cents,
        unit_price_unit=unit,
        nutri_score=_nutri_score(item.get("icons")),
        path=_path(item.get("taxonomyPath")),
        image_url=_image(item.get("imagePack")),
        orderable=orderable if isinstance(orderable, bool) else None,
        availability_label=_text(availability.get("availabilityLabel")),
    )


def parse_page(value: Any) -> CataloguePage:
    """Read one productSearch result.

    A product without an integer id or a title, or one AH marks deactivated, is left out. An
    unusable optional field counts as missing.

    :param value: The result as AH sent it.
    :return: The page.
    :raises AHFormatError: If the total or the product list is missing.
    """
    page = value.get("page") if isinstance(value, dict) else None
    total = page.get("totalElements") if isinstance(page, dict) else None
    if not isinstance(total, int) or isinstance(total, bool):
        raise AHFormatError(FORMAT_ID, "page.totalElements", "total missing")
    products = value.get("products") if isinstance(value, dict) else None
    if not isinstance(products, list):
        raise AHFormatError(FORMAT_ID, "products", "product list missing")
    items = [
        _item(item)
        for item in products
        if isinstance(item, dict)
        and _is_int(item.get("id"))
        and isinstance(item.get("title"), str)
        and item.get("isDeactivated") is not True
    ]
    ids = frozenset(
        item["id"] for item in products if isinstance(item, dict) and _is_int(item.get("id"))
    )
    return CataloguePage(total=total, items=items, count=len(products), ids=ids)
