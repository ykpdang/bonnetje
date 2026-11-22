"""AH's product search: the GraphQL query and the products it returns.

productSearch(input: {query, size, page}) returns products like product(id), including
products AH no longer sells, which have no category. Only the fields needed to compare titles
and take a category are asked for.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

SEARCH_SIZE = 10
SEARCH_FIELDS = "products { id title brand taxonomyPath { id name } }"


@dataclass(frozen=True)
class SearchHit:
    """One product in AH's search results. path is its category path, top level first."""

    webshop_id: int
    title: str
    brand: str | None
    path: list[tuple[int, str]]


def search_request(texts: Sequence[str]) -> tuple[str, dict[str, str]]:
    """Build one query that searches for several texts.

    The texts go in variables, so they need no escaping; the results are aliased s0..sN.

    :param texts: The search texts.
    :return: The query text and its variables.
    """
    params = ", ".join(f"$q{index}: String!" for index in range(len(texts)))
    fields = " ".join(
        f"s{index}: productSearch(input: {{query: $q{index}, size: {SEARCH_SIZE}, page: 0}})"
        f" {{ {SEARCH_FIELDS} }}"
        for index in range(len(texts))
    )
    return f"query ({params}) {{ {fields} }}", {f"q{i}": text for i, text in enumerate(texts)}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _path(nodes: Any) -> list[tuple[int, str]]:
    if not isinstance(nodes, list):
        return []
    path = [
        (node["id"], node["name"])
        for node in nodes
        if isinstance(node, dict) and _is_int(node.get("id")) and isinstance(node.get("name"), str)
    ]
    return path if len(path) == len(nodes) else []


def parse_hits(value: Any) -> list[SearchHit]:
    """Read the products of one productSearch result.

    A product without an integer id or a title is left out. An unusable category path
    counts as none.

    :param value: The result as AH sent it.
    :return: The products in AH's order.
    """
    products = value.get("products") if isinstance(value, dict) else None
    if not isinstance(products, list):
        return []
    return [
        SearchHit(
            webshop_id=item["id"],
            title=item["title"],
            brand=item.get("brand") if isinstance(item.get("brand"), str) else None,
            path=_path(item.get("taxonomyPath")),
        )
        for item in products
        if isinstance(item, dict) and _is_int(item.get("id")) and isinstance(item.get("title"), str)
    ]
