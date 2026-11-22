"""AH's similar products: the GraphQL productAlternatives list.

AH ranks the list by similarity: the same product in other packs first, then the same brand,
then other brands of the same kind. It is the same for everyone, so the instance's anonymous
session can read it. Several products are asked for in one request, each under its own alias.
"""

from collections.abc import Sequence
from typing import Any

SIZE = 10
PER_REQUEST = 25


def similar_query(webshop_ids: Sequence[int]) -> str:
    """Build the query for the similar products of some products.

    :param webshop_ids: The products; the result of the n-th is aliased p<n>.
    :return: The query text.
    """
    parts = " ".join(
        f"p{index}: productAlternatives(id: {webshop_id}, size: {SIZE}) {{ products {{ id }} }}"
        for index, webshop_id in enumerate(webshop_ids)
    )
    return f"query {{ {parts} }}"


def parse_similar(data: dict[str, Any], webshop_ids: Sequence[int]) -> dict[int, list[int]]:
    """Read a similar_query result.

    :param data: The data part of the response.
    :param webshop_ids: The products, in the order the query was built with.
    :return: The similar products' ids per product, most similar first; a product AH answered
        without a list gets an empty one.
    """
    found: dict[int, list[int]] = {}
    for index, webshop_id in enumerate(webshop_ids):
        value = data.get(f"p{index}")
        products = value.get("products") if isinstance(value, dict) else None
        listed = products if isinstance(products, list) else []
        found[webshop_id] = [
            product["id"]
            for product in listed
            if isinstance(product, dict)
            and isinstance(product.get("id"), int)
            and not isinstance(product.get("id"), bool)
        ]
    return found
