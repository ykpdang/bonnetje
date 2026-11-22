"""Product format product.gql.2: the full GraphQL product(id) shape of 2026-11-21.

The query asks for every product field known to carry data: prices and offers, unit price,
availability, images, properties, the trade item (barcode, nutrients, ingredients, allergens)
and the category path. The whole product object is stored, so later features can read it
without asking AH again.

Core fields must be present with the right type, or parse raises AHFormatError. Optional
fields may be missing or unusable: they then become None (or an empty path) and parse adds a
warning. A null optional field is a normal value and gives no warning.

AH's prices depend on the logged-in member: an offer of that member (Bonus Premium or any other
member-specific kind) shows up in priceV2 and price. Only NATIONAL and AHONLINE offers are the
same for everyone. strip_personal splits every other offer off, so the shared product data only
holds prices that are the same for everyone.
"""

import copy
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr, ValidationError

from bonnetje.ah.formats.product_gql_1 import taxonomy_path
from bonnetje.ah.parse import (
    AHFormatError,
    ParsedDetails,
    ParsedNetContent,
    ParsedNutrient,
    ParsedOffer,
    ParsedProduct,
    to_cents,
)

FORMAT_ID = "product.gql.2"
PARSER_REV = 1

FIELDS = "...P"

FRAGMENTS = (
    "fragment P on Product {"
    " id hqId title brand category salesUnitSize summary highlights additionalInformation"
    " privateLabel icons webPath shopType ageCheck isMedicine isDeactivated isSample hasListPrice"
    " taxonomyPath { id name }"
    " taxonomies { id name slug parents }"
    " priceV2 {"
    " now { amount } was { amount }"
    " unitInfo { description price { amount } }"
    " discount { type title description subtitle promotionType segmentId segmentType theme"
    " productCount tieredOffer }"
    " promotionLabel { type tiers { mechanism description amount price percentage count"
    " freeCount unit } }"
    " promotionLabels { title variant topText centerText bottomText }"
    " }"
    " price {"
    " now { amount } was { amount }"
    " unitInfo { description price { amount } }"
    " discount { type description segmentId }"
    " }"
    " availability { isOrderable isVisible availabilityLabel maxUnits"
    " online { status availableFrom } }"
    " imagePack { angle small { url width height } medium { url width height }"
    " large { url width height } }"
    " properties { code values }"
    " variants { type label product { id } }"
    " tradeItem {"
    " gtin"
    " contents { statement netContents }"
    " nutritions { basisQuantity basisQuantityDescription preparationState servingSize"
    " nutrients { type name value dailyValue } }"
    " ingredients { statement allergens { contains mayContain freeFrom list } }"
    " storage { instructions }"
    " usage { instructions }"
    " origin { provenance }"
    " description { descriptions }"
    " feedingInstructions { statement }"
    " contact { name address }"
    " }"
    " }"
)

SHARED_OFFER_TYPES = {"NATIONAL", "AHONLINE"}
PREMIUM_MARKER = "PREMIUM"
IMAGE_SIZES = ("large", "medium", "small")


class Model(BaseModel):
    """The product object. Only id, hqId and title are core fields."""

    model_config = ConfigDict(extra="ignore")

    id: StrictInt
    hqId: StrictInt
    title: StrictStr
    brand: Any | None = None
    category: Any | None = None
    salesUnitSize: Any | None = None
    taxonomyPath: Any | None = None
    taxonomies: Any | None = None
    priceV2: Any | None = None
    price: Any | None = None
    availability: Any | None = None
    imagePack: Any | None = None
    properties: Any | None = None
    icons: Any | None = None
    tradeItem: Any | None = None
    privateLabel: Any | None = None


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _money_cents(value: Any) -> int | None:
    """Return the cents of a Money-shaped value, or None if it is not one."""
    if isinstance(value, dict) and _is_number(value.get("amount")):
        return to_cents(value["amount"])
    return None


def _text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _is_node(node: Any) -> bool:
    return isinstance(node, dict) and _is_int(node.get("id")) and isinstance(node.get("name"), str)


def _is_personal(price_v2: Any) -> bool:
    """Tell whether a priceV2 object holds an offer that may be for the logged-in member only.

    Only NATIONAL and AHONLINE offers are the same for everyone. An offer of any other or of
    an unknown type counts as personal, as does one marked PREMIUM in its segment type or theme.
    """
    if not isinstance(price_v2, dict):
        return False
    discount = price_v2.get("discount")
    label = price_v2.get("promotionLabel")
    if isinstance(discount, dict):
        kind = discount.get("promotionType")
        markers = {discount.get("segmentType"), discount.get("theme")}
    elif isinstance(label, dict) and (label.get("type") or label.get("tiers")):
        kind = label.get("type")
        markers = set()
    else:
        return discount is not None or label is not None
    return kind not in SHARED_OFFER_TYPES or PREMIUM_MARKER in markers


def _v1_personal(price: Any, price_v2: Any) -> bool:
    """Tell whether a price object holds a member's own discount that priceV2 does not show.

    The price object shows a member's own percentage discount and national multi-buy offers,
    but not national price cuts. A discount in it from another offer (segment) than priceV2's
    is the member's own: for example a Premium 10% next to a national "2e halve prijs". Online
    bundles have no segment and are never personal.
    """
    discount = price.get("discount") if isinstance(price, dict) else None
    if not isinstance(discount, dict) or discount.get("type") == "Bundle":
        return False
    v2_discount = price_v2.get("discount") if isinstance(price_v2, dict) else None
    v2_segment = v2_discount.get("segmentId") if isinstance(v2_discount, dict) else None
    return discount.get("segmentId") != v2_segment


def strip_personal(raw: Any) -> tuple[Any, dict[str, Any] | None]:
    """Split a member's own prices off a product object.

    When priceV2 holds a personal offer, the shared copy gets the regular price as its current
    price and no offer, in both priceV2 and price. When only price holds a member's own
    discount, only price is reset. The unit prices stay: AH computes them from the regular
    price.

    :param raw: The product object as AH sent it.
    :return: The shared copy, and the original priceV2 and price objects when something was
        removed, else None. A value that is not an object is returned as it is.
    """
    if not isinstance(raw, dict):
        return raw, None
    price_v2 = raw.get("priceV2")
    price = raw.get("price")
    personal_v2 = _is_personal(price_v2)
    personal_v1 = personal_v2 or _v1_personal(price, price_v2)
    if not personal_v1:
        return raw, None
    shared = copy.deepcopy(raw)
    if personal_v2 and isinstance(price_v2, dict):
        shared_v2 = shared["priceV2"]
        shared_v2["now"] = copy.deepcopy(price_v2.get("was"))
        shared_v2["discount"] = None
        shared_v2["promotionLabel"] = None
        shared_v2["promotionLabels"] = []
    if isinstance(price, dict):
        shared_v1 = shared["price"]
        shared_v1["now"] = copy.deepcopy(price.get("was"))
        shared_v1["discount"] = None
    return shared, {"priceV2": copy.deepcopy(price_v2), "price": copy.deepcopy(price)}


def _offer(price_v2: dict[str, Any], warnings: list[str]) -> ParsedOffer | None:
    """Return the offer of a priceV2 object from its discount and its first tier.

    :param price_v2: The priceV2 object.
    :param warnings: Gets a warning for each unusable part.
    :return: The offer, or None when there is neither a discount nor a tier.
    """
    discount = price_v2.get("discount")
    label = price_v2.get("promotionLabel")
    if discount is not None and not isinstance(discount, dict):
        warnings.append("priceV2.discount unusable")
        discount = None
    tier: dict[str, Any] = {}
    tiers = label.get("tiers") if isinstance(label, dict) else None
    if isinstance(tiers, list) and tiers and isinstance(tiers[0], dict):
        tier = tiers[0]
    elif label is not None and (not isinstance(label, dict) or tiers):
        warnings.append("priceV2.promotionLabel unusable")
    if discount is None and not tier:
        return None
    discount = discount or {}
    price = tier.get("price")
    return ParsedOffer(
        kind=_text_or_none(discount.get("promotionType")),
        title=_text_or_none(discount.get("title")),
        description=_text_or_none(discount.get("description"))
        or _text_or_none(tier.get("description")),
        theme=_text_or_none(discount.get("theme")),
        segment_id=discount.get("segmentId") if _is_int(discount.get("segmentId")) else None,
        mechanism=_text_or_none(tier.get("mechanism")),
        percentage=_float_or_none(tier.get("percentage")),
        price_cents=to_cents(price) if _is_number(price) else None,
        count=tier.get("count") if _is_int(tier.get("count")) else None,
        free_count=tier.get("freeCount") if _is_int(tier.get("freeCount")) else None,
        unit=_text_or_none(tier.get("unit")),
    )


def personal_offer(raw: Any) -> tuple[int | None, ParsedOffer | None] | None:
    """Return a member's own price and offer on a product, if AH shows one.

    With a personal offer in priceV2, that is priceV2's current price and offer. With a
    member's own discount only in price, it is price's current price and an offer of kind
    "PERSONAL" with that discount's description and segment.

    :param raw: The product object as AH sent it to the member.
    :return: (price in cents, offer), or None without an own offer.
    """
    if not isinstance(raw, dict):
        return None
    price_v2 = raw.get("priceV2")
    price = raw.get("price")
    if _is_personal(price_v2) and isinstance(price_v2, dict):
        return _money_cents(price_v2.get("now")), _offer(price_v2, [])
    if not _v1_personal(price, price_v2) or not isinstance(price, dict):
        return None
    discount = price["discount"]
    segment = discount.get("segmentId")
    offer = ParsedOffer(
        kind="PERSONAL",
        title=None,
        description=_text_or_none(discount.get("description")),
        theme=None,
        segment_id=segment if _is_int(segment) else None,
        mechanism=None,
        percentage=None,
        price_cents=None,
        count=None,
        free_count=None,
        unit=None,
    )
    return _money_cents(price.get("now")), offer


class _Reader:
    """Reads optional fields of one product and collects warnings about them."""

    def __init__(self, model: Model) -> None:
        self.model = model
        self.warnings: list[str] = []

    def field(self, name: str) -> tuple[bool, Any]:
        """Return whether a field was sent and its value; warn when it was not sent."""
        if name not in self.model.model_fields_set:
            self.warnings.append(f"{name} missing")
            return False, None
        return True, getattr(self.model, name)

    def unusable(self, name: str) -> None:
        self.warnings.append(f"{name} unusable")

    def text(self, name: str) -> str | None:
        sent, value = self.field(name)
        if not sent or value is None:
            return None
        if not isinstance(value, str):
            self.unusable(name)
            return None
        return value

    def flag(self, name: str) -> bool | None:
        sent, value = self.field(name)
        if not sent or value is None:
            return None
        if not isinstance(value, bool):
            self.unusable(name)
            return None
        return value

    def path(self, category: str | None) -> list[tuple[int, str]]:
        """Return the category path from taxonomyPath, else from taxonomies."""
        sent, nodes = self.field("taxonomyPath")
        if sent and isinstance(nodes, list) and nodes:
            if all(_is_node(node) for node in nodes):
                return [(node["id"], node["name"]) for node in nodes]
            self.unusable("taxonomyPath")
        elif sent and nodes is not None and not isinstance(nodes, list):
            self.unusable("taxonomyPath")
        sent, nodes = self.field("taxonomies")
        if not sent or nodes is None:
            return []
        if not isinstance(nodes, list) or not all(_is_node(node) for node in nodes):
            self.unusable("taxonomies")
            return []
        return taxonomy_path(nodes, category)

    def money(self, parent: dict[str, Any], name: str, where: str) -> int | None:
        value = parent.get(name)
        if value is None:
            return None
        cents = _money_cents(value)
        if cents is None:
            self.unusable(f"{where}.{name}")
        return cents

    def unit_price(
        self, price_v2: dict[str, Any] | None, price: dict[str, Any] | None
    ) -> tuple[int | None, str | None]:
        """Return the regular price per KG or LT, from priceV2 or else from price.

        priceV2 drops its unit price during some offers; price keeps it.
        """
        for where, parent in (("priceV2", price_v2), ("price", price)):
            info = parent.get("unitInfo") if parent is not None else None
            if info is None:
                continue
            if not isinstance(info, dict) or not isinstance(info.get("description"), str | None):
                self.unusable(f"{where}.unitInfo")
                continue
            unit = info.get("description")
            cents = _money_cents(info.get("price"))
            if unit is not None and cents is not None:
                return cents, unit
        return None, None

    def prices(self) -> tuple[int | None, int | None, int | None, str | None, ParsedOffer | None]:
        """Return was, now, unit price, unit and offer."""
        sent, price_v2 = self.field("priceV2")
        if sent and price_v2 is not None and not isinstance(price_v2, dict):
            self.unusable("priceV2")
            price_v2 = None
        sent, price = self.field("price")
        if sent and price is not None and not isinstance(price, dict):
            self.unusable("price")
            price = None
        if price_v2 is None:
            unit_cents, unit = self.unit_price(None, price)
            return None, None, unit_cents, unit, None
        was = self.money(price_v2, "was", "priceV2")
        now = self.money(price_v2, "now", "priceV2")
        unit_cents, unit = self.unit_price(price_v2, price)
        return was, now, unit_cents, unit, _offer(price_v2, self.warnings)

    def gtin(self) -> str | None:
        sent, item = self.field("tradeItem")
        if not sent or item is None:
            return None
        if not isinstance(item, dict) or not isinstance(item.get("gtin"), str | None):
            self.unusable("tradeItem")
            return None
        return item.get("gtin")

    def nutri_score(self) -> str | None:
        """Return the Nutri-Score letter from properties, else from icons."""
        sent, properties = self.field("properties")
        if sent and properties is not None:
            if not isinstance(properties, list):
                self.unusable("properties")
            else:
                for prop in properties:
                    if not isinstance(prop, dict) or prop.get("code") != "nutriscore":
                        continue
                    values = prop.get("values")
                    if isinstance(values, list) and values and isinstance(values[0], str):
                        return values[0]
        sent, icons = self.field("icons")
        if not sent or icons is None:
            return None
        if not isinstance(icons, list):
            self.unusable("icons")
            return None
        for icon in icons:
            if isinstance(icon, str) and icon.startswith("NUTRISCORE_"):
                return icon.removeprefix("NUTRISCORE_")
        return None

    def image_url(self) -> str | None:
        """Return the largest picture of the HERO angle, else of the first angle."""
        sent, pack = self.field("imagePack")
        if not sent or pack is None:
            return None
        if not isinstance(pack, list) or not all(isinstance(angle, dict) for angle in pack):
            self.unusable("imagePack")
            return None
        if not pack:
            return None
        hero = next((angle for angle in pack if angle.get("angle") == "HERO"), pack[0])
        for size in IMAGE_SIZES:
            picture = hero.get(size)
            if isinstance(picture, dict) and isinstance(picture.get("url"), str):
                return picture["url"]
        self.unusable("imagePack")
        return None

    def availability(self) -> tuple[bool | None, str | None]:
        sent, value = self.field("availability")
        if not sent or value is None:
            return None, None
        orderable = value.get("isOrderable") if isinstance(value, dict) else None
        label = value.get("availabilityLabel") if isinstance(value, dict) else None
        if (
            not isinstance(value, dict)
            or not isinstance(orderable, bool | None)
            or not isinstance(label, str | None)
        ):
            self.unusable("availability")
            return None, None
        return orderable, label


# Diet and property flags in the order they are shown, each with the icons and the property
# codes that set it. A property sets a flag when it has a value; sp_exclude_ codes mean the
# opposite and are not listed.
FLAG_SOURCES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("organic", ("ORGANIC",), ("np_biologisch",)),
    ("vegan", ("VEGAN",), ("sp_include_dieet_veganistisch",)),
    ("vegetarian", ("VEGETARIAN",), ("sp_include_dieet_vegetarisch",)),
    ("gluten_free", (), ("sp_include_intolerance_geen_gluten",)),
    ("lactose_free", (), ("sp_include_intolerance_geen_lactose",)),
    ("local", ("LOCALLY_PRODUCED",), ("np_lokaal",)),
    ("frozen", ("FROZEN",), ("diepvries",)),
)
NET_UNITS = {
    "gram": "g",
    "kilogram": "kg",
    "milliliter": "ml",
    "centiliter": "cl",
    "liter": "l",
    "stuks": "piece",
    "stuk": "piece",
}
DELISTED_LABEL = "uit het assortiment"
STORE_ONLY_LABEL = "alleen in de winkel"
# Origin lines that are about something else than the country.
ORIGIN_SKIP = ("klasse", "het land van oorsprong")
_AMOUNT = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s+(\S.*?)\s*$")
_WHOLE_DECIMAL = re.compile(r"\b([0-9]+)\.0+\b")
_INGREDIENTS_LABEL = re.compile(r"^\s*ingredi[eë]nten\s*:\s*", re.IGNORECASE)


def _texts(value: Any) -> tuple[str, ...]:
    """Return the non-blank strings of a list, stripped; anything else gives none."""
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())


def _child(parent: Any, name: str) -> Any:
    return parent.get(name) if isinstance(parent, dict) else None


def _amount_text(text: str) -> str:
    """Drop zero decimals from the numbers of a text: "71.0 kJ" becomes "71 kJ"."""
    return _WHOLE_DECIMAL.sub(r"\1", text.strip())


def _per_hundred(basis: Any) -> bool:
    """Tell whether a nutrition table's basis quantity starts with 100 ("100.0 Gram", "100 g")."""
    match = re.match(r"\s*(\d+(?:[.,]\d+)?)", str(basis or ""))
    return match is not None and float(match.group(1).replace(",", ".")) == 100.0


def _nutrition(trade_item: Any) -> tuple[str | None, tuple[ParsedNutrient, ...]]:
    """Return the basis and rows of the nutrition table per 100 g or ml, else of the first."""
    listed = _child(trade_item, "nutritions")
    tables = (
        [table for table in listed if isinstance(table, dict)] if isinstance(listed, list) else []
    )
    if not tables:
        return None, ()
    table = next((t for t in tables if _per_hundred(t.get("basisQuantity"))), tables[0])
    rows = tuple(
        ParsedNutrient(
            _text_or_none(row.get("type")), row["name"].strip(), _amount_text(row["value"])
        )
        for row in (table["nutrients"] if isinstance(table.get("nutrients"), list) else [])
        if isinstance(row, dict)
        and isinstance(row.get("name"), str)
        and isinstance(row.get("value"), str)
        and row["name"].strip()
        and row["value"].strip()
    )
    basis = None
    found = _AMOUNT.match(str(table.get("basisQuantity") or ""))
    if found and rows:
        amount, unit = found.groups()
        basis = f"{_amount_text(amount)} {NET_UNITS.get(unit.lower(), unit)}"
    return basis, rows


def _net_contents(trade_item: Any) -> tuple[ParsedNetContent, ...]:
    found = []
    for text in _texts(_child(_child(trade_item, "contents"), "netContents")):
        match = _AMOUNT.match(text)
        if match:
            amount, unit = match.groups()
            found.append(ParsedNetContent(float(amount), NET_UNITS.get(unit.lower(), unit)))
    return tuple(found)


def _ingredients(trade_item: Any) -> str | None:
    statement = _child(_child(trade_item, "ingredients"), "statement")
    if not isinstance(statement, str):
        return None
    return _INGREDIENTS_LABEL.sub("", statement).strip() or None


def _origin(trade_item: Any) -> tuple[str, ...]:
    """Return the countries of a month table ("#Januari;\\tSpanje"), then the other lines."""
    countries: list[str] = []
    other: list[str] = []
    for line in _texts(_child(_child(trade_item, "origin"), "provenance")):
        if line.lower().startswith(ORIGIN_SKIP):
            continue
        if not line.startswith("#"):
            other.append(line)
            continue
        cells = line.removeprefix("#").split(";", 1)
        if len(cells) < 2 or cells[0].strip().lower() == "maand":
            continue
        for country in cells[1].split("/"):
            if country.strip() and country.strip() not in countries:
                countries.append(country.strip())
    return tuple(countries + other)


def _flags(raw: dict[str, Any]) -> tuple[str, ...]:
    icons = set(_texts(raw.get("icons")))
    properties = raw.get("properties")
    codes = {
        prop["code"]
        for prop in (properties if isinstance(properties, list) else [])
        if isinstance(prop, dict)
        and isinstance(prop.get("code"), str)
        and _texts(prop.get("values"))
    }
    flags = [
        flag
        for flag, flag_icons, flag_codes in FLAG_SOURCES
        if icons.intersection(flag_icons) or codes.intersection(flag_codes)
    ]
    if "vegan" in flags and "vegetarian" in flags:
        flags.remove("vegetarian")
    return tuple(flags)


def _nutri_score(raw: dict[str, Any]) -> str | None:
    properties = raw.get("properties")
    for prop in properties if isinstance(properties, list) else []:
        if isinstance(prop, dict) and prop.get("code") == "nutriscore":
            values = _texts(prop.get("values"))
            if values:
                return values[0]
    for icon in _texts(raw.get("icons")):
        if icon.startswith("NUTRISCORE_"):
            return icon.removeprefix("NUTRISCORE_")
    return None


type Availability = Literal["delisted", "store_only", "other"]


def _availability(raw: dict[str, Any]) -> tuple[Availability | None, str | None]:
    label = _child(raw.get("availability"), "availabilityLabel")
    label = label.strip() if isinstance(label, str) and label.strip() else None
    if raw.get("isDeactivated") is True or (label and label.lower() == DELISTED_LABEL):
        return "delisted", None
    if label and label.lower() == STORE_ONLY_LABEL:
        return "store_only", None
    if label:
        return "other", label
    return None, None


def details(raw: dict[str, Any]) -> ParsedDetails:
    """Read the facts shown on a product's page from a stored product object.

    Unlike parse, this never fails and gives no warnings: a missing or unusable field only
    leaves its fact out.

    :param raw: The product object as stored.
    :return: The facts.
    """
    trade_item = raw.get("tradeItem")
    allergens = _child(_child(trade_item, "ingredients"), "allergens")
    basis, nutrients = _nutrition(trade_item)
    gtin = _child(trade_item, "gtin")
    availability, label = _availability(raw)
    return ParsedDetails(
        nutri_score=_nutri_score(raw),
        nutrition_basis=basis,
        nutrients=nutrients,
        ingredients=_ingredients(trade_item),
        allergens_contains=_texts(_child(allergens, "contains")),
        allergens_may_contain=_texts(_child(allergens, "mayContain")),
        flags=_flags(raw),
        net_contents=_net_contents(trade_item),
        storage=_texts(_child(_child(trade_item, "storage"), "instructions")),
        origin=_origin(trade_item),
        gtin=(gtin.strip() or None) if isinstance(gtin, str) else None,
        availability=availability,
        availability_label=label,
    )


def parse(raw: dict[str, Any]) -> tuple[ParsedProduct, list[str]]:
    """Translate one product into the app's structure.

    :param raw: The product object from the GraphQL response.
    :return: The product and warnings about optional fields, such as "brand missing".
    :raises AHFormatError: If a core field is missing or has the wrong type. The field path is
        dotted, for example "title".
    """
    try:
        model = Model.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        path = ".".join(str(part) for part in first["loc"])
        raise AHFormatError(FORMAT_ID, path, first["msg"]) from None
    read = _Reader(model)
    brand = read.text("brand")
    category = read.text("category")
    size = read.text("salesUnitSize")
    path = read.path(category)
    was, now, unit_cents, unit, offer = read.prices()
    orderable, availability_label = read.availability()
    product = ParsedProduct(
        webshop_id=model.id,
        hq_id=model.hqId,
        title=model.title,
        brand=brand,
        sales_unit_size=size,
        path=path,
        was_cents=was,
        now_cents=now,
        unit_price_cents=unit_cents,
        unit_price_unit=unit,
        offer=offer,
        gtin=read.gtin(),
        nutri_score=read.nutri_score(),
        image_url=read.image_url(),
        orderable=orderable,
        availability_label=availability_label,
        private_label=read.flag("privateLabel"),
    )
    return product, read.warnings
