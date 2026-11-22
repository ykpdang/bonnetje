"""Registry of AH response format versions.

AH's API has no versions, so each response shape the app understands is a named format
version with its own module. A module bundles the GraphQL queries, a strict description of the
response (pydantic models) and a translator (parse) into the app's own structure from
bonnetje.ah.parse.

The format id is stored with every raw response, and parsed_with(format id) is stored with the
rows built from it, so old responses can always be parsed again with the format they came in.

A product module defines FIELDS, the selection asked for each product, and may define
FRAGMENTS, GraphQL fragments that FIELDS use. A product module with prices also defines
strip_personal and personal_offer, which split a member's own offer off the shared data. A
product module may define details, which reads the facts shown on the product page (nutrients,
ingredients, allergens and so on) from a stored product object.

To add a new format version when AH changes its shape:

1. Copy the newest module, for example receipt_gql_2.py to receipt_gql_3.py.
2. Give the copy the next FORMAT_ID ("receipt.gql.3"), set its PARSER_REV to 1 and change it
   to the new shape.
3. Register it in RECEIPT_FORMATS and point CURRENT_RECEIPT_FORMAT at it.

Never edit or remove an old version's parsing in a way that changes its output: stored
responses depend on it. A bug fix to an old version's translator raises that module's
PARSER_REV, so rows it built earlier get rebuilt.
"""

from types import ModuleType
from typing import Any

from bonnetje.ah.formats import product_gql_1, product_gql_2, receipt_gql_1, receipt_gql_2
from bonnetje.ah.parse import ParsedProduct, ParsedReceipt

RECEIPT_FORMATS: dict[str, ModuleType] = {
    receipt_gql_1.FORMAT_ID: receipt_gql_1,
    receipt_gql_2.FORMAT_ID: receipt_gql_2,
}
CURRENT_RECEIPT_FORMAT = "receipt.gql.2"
PRODUCT_FORMATS: dict[str, ModuleType] = {
    product_gql_1.FORMAT_ID: product_gql_1,
    product_gql_2.FORMAT_ID: product_gql_2,
}
CURRENT_PRODUCT_FORMAT = "product.gql.2"


def parse_product(fmt: str, raw: dict[str, Any]) -> ParsedProduct:
    """Parse a product with the given format version.

    :param fmt: A format id, for example "product.gql.1".
    :param raw: The product object as AH sent it.
    :return: The product.
    :raises KeyError: If the format id is unknown.
    :raises AHFormatError: If the response does not match the format.
    """
    return PRODUCT_FORMATS[fmt].parse(raw)[0]


def parse_receipt(
    fmt: str, list_item: dict[str, Any], detail: dict[str, Any]
) -> tuple[ParsedReceipt, list[str]]:
    """Parse a receipt with the given format version.

    How a receipt adds up, found in recorded receipts from 2024 to 2026: the total equals the
    line amounts, plus each line's deposit (a total for the line, not per unit, paid on top of
    the amount), plus the discounts (negative), plus the savings stamps (koopzegels) bought at
    the till, which are not product lines. Some 2024 receipts include the deposit in the line
    amount and report no deposit; they add up as well.

    :param fmt: A format id, for example "receipt.gql.1".
    :param list_item: The receipt's entry from the receipt list.
    :param detail: The receipt detail.
    :return: The receipt and warnings about optional fields.
    :raises KeyError: If the format id is unknown.
    :raises AHFormatError: If the response does not match the format.
    """
    return RECEIPT_FORMATS[fmt].parse(list_item, detail)


def parsed_with(fmt: str) -> str:
    """Return the translator revision label stored with rows built by a format.

    :param fmt: A format id.
    :return: For example "receipt.gql.1@1".
    :raises KeyError: If the format id is unknown.
    """
    module = RECEIPT_FORMATS[fmt]
    return f"{module.FORMAT_ID}@{module.PARSER_REV}"


def product_parsed_with(fmt: str) -> str:
    """Return the translator revision label stored with products built by a format.

    :param fmt: A product format id.
    :return: For example "product.gql.1@1".
    :raises KeyError: If the format id is unknown.
    """
    module = PRODUCT_FORMATS[fmt]
    return f"{module.FORMAT_ID}@{module.PARSER_REV}"
