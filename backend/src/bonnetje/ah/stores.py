"""AH stores, and which products a store carries.

storesSearch finds stores near a postal code, nearest first; storesInformation gives one
store. Whether a store carries a product is the product's
availability.storeSpecificAssortmentStatus, which AH only fills in for a request that names
the store as the favourite store (see AHClient.graphql). It is the same for everyone, so the
instance's anonymous session can ask. Many products are asked for in one request, each under
its own alias.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

SEARCH_LIMIT = 10
PER_REQUEST = 50
IN_STORE = "IN_ASSORTMENT"
NOT_IN_STORE = "NOT_IN_ASSORTMENT"
STATUSES = frozenset({IN_STORE, NOT_IN_STORE})
STORE_FIELDS = "id name storeType address { street houseNumber houseNumberExtra postalCode city }"
_POSTAL_CODE = re.compile(r"^\s*(\d{4})\s*([A-Za-z]{2})?\s*$")


@dataclass(frozen=True)
class Store:
    """An AH store and its address."""

    id: int
    name: str | None
    store_type: str | None
    street: str | None
    house_number: str | None
    house_number_extra: str | None
    postal_code: str | None
    city: str | None


def search_text(text: str) -> str:
    """Write a search the way AH's store search takes it.

    :param text: What the user typed: a postal code, with or without its space and letters,
        or a place.
    :return: A postal code as 1234AB (or 1234 without letters), anything else trimmed.
    """
    match = _POSTAL_CODE.match(text)
    if match is None:
        return text.strip()
    return match.group(1) + (match.group(2) or "").upper()


def search_request(text: str) -> tuple[str, dict[str, str]]:
    """Build the query for the stores near a postal code or place.

    :param text: The search, from search_text.
    :return: The query text and its variables.
    """
    query = (
        "query StoresSearch($postalCode: String!) {"
        f" storesSearch(filter: {{postalCode: $postalCode}}, limit: {SEARCH_LIMIT})"
        f" {{ result {{ {STORE_FIELDS} }} }} }}"
    )
    return query, {"postalCode": text}


def information_request(store_id: int) -> tuple[str, dict[str, int]]:
    """Build the query for one store's details.

    :param store_id: The store.
    :return: The query text and its variables.
    """
    query = (
        f"query StoresInformation($id: Int!) {{ storesInformation(id: $id) {{ {STORE_FIELDS} }} }}"
    )
    return query, {"id": store_id}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def parse_store(value: Any) -> Store | None:
    """Read one store as AH sent it.

    :param value: The store object.
    :return: The store, or None without an integer id.
    """
    if not isinstance(value, dict) or not _is_int(value.get("id")):
        return None
    address = value.get("address")
    address = address if isinstance(address, dict) else {}
    return Store(
        id=value["id"],
        name=_text(value.get("name")),
        store_type=_text(value.get("storeType")),
        street=_text(address.get("street")),
        house_number=_text(address.get("houseNumber")),
        house_number_extra=_text(address.get("houseNumberExtra")),
        postal_code=_text(address.get("postalCode")),
        city=_text(address.get("city")),
    )


def parse_search(data: dict[str, Any]) -> list[Store]:
    """Read a search_request result.

    :param data: The data part of the response.
    :return: The stores in AH's order (nearest first), without unreadable ones and repeats.
    """
    found = data.get("storesSearch")
    result = found.get("result") if isinstance(found, dict) else None
    stores: list[Store] = []
    seen: set[int] = set()
    for value in result if isinstance(result, list) else []:
        store = parse_store(value)
        if store is not None and store.id not in seen:
            seen.add(store.id)
            stores.append(store)
    return stores


def assortment_query(webshop_ids: Sequence[int]) -> str:
    """Build the query for whether the favourite store carries some products.

    :param webshop_ids: The products; the result of the n-th is aliased p<n>.
    :return: The query text.
    """
    fields = "{ availability { storeSpecificAssortmentStatus } }"
    parts = " ".join(
        f"p{index}: product(id: {webshop_id}) {fields}"
        for index, webshop_id in enumerate(webshop_ids)
    )
    return f"query ProductStoreAssortment {{ {parts} }}"


def parse_assortment(
    data: dict[str, Any], errors: Sequence[Any], webshop_ids: Sequence[int]
) -> tuple[dict[int, str | None], set[int]]:
    """Read an assortment_query result.

    A product fails when an error names its alias, or when its alias is missing from the data
    (as when the whole query failed). A product AH answered without a known status (no
    product, no availability, or another status) gets None: AH said nothing about the store.

    :param data: The data part of the response.
    :param errors: The errors of the response.
    :param webshop_ids: The products, in the order the query was built with.
    :return: The status of each product that did not fail, and the products that failed.
    """
    named = {
        error["path"][0]
        for error in errors
        if isinstance(error, dict)
        and isinstance(error.get("path"), list)
        and error["path"]
        and isinstance(error["path"][0], str)
    }
    statuses: dict[int, str | None] = {}
    failed: set[int] = set()
    for index, webshop_id in enumerate(webshop_ids):
        alias = f"p{index}"
        if alias in named or alias not in data:
            failed.add(webshop_id)
            continue
        value = data[alias]
        availability = value.get("availability") if isinstance(value, dict) else None
        status = (
            availability.get("storeSpecificAssortmentStatus")
            if isinstance(availability, dict)
            else None
        )
        statuses[webshop_id] = status if status in STATUSES else None
    return statuses, failed
