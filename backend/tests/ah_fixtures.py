"""Loaders for the recorded AH responses in tests/fixtures/ah."""

import copy
import json
from pathlib import Path
from typing import Any

AH_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "ah"


def load_ah_fixture(name: str) -> Any:
    """Return the decoded content of one fixture file.

    :param name: The file name, for example receipt_R0001.json.
    :return: The decoded JSON.
    """
    return json.loads((AH_FIXTURES_DIR / name).read_text(encoding="utf-8"))


def recorded_receipt_ids() -> list[str]:
    """Return the ids of every recorded receipt detail.

    :return: Ids like R0001, sorted.
    """
    return sorted(path.stem.removeprefix("receipt_") for path in AH_FIXTURES_DIR.glob("receipt_R*"))


def receipt_pair(receipt_id: str, fmt: str = "gql1") -> tuple[dict[str, Any], dict[str, Any]]:
    """Return a receipt's list item and detail as parse expects them.

    Each call returns fresh copies, so tests may change them. Both formats share the list
    items: receipt.gql.2 asks for the same list fields.

    :param receipt_id: An id like R0001.
    :param fmt: "gql1" for the receipt.gql.1 detail, "gql2" for the receipt.gql.2 detail.
    :return: The posReceipts list item and the posReceiptDetails object.
    """
    name = f"receipt_{receipt_id}.json" if fmt == "gql1" else f"gql2/receipt_{receipt_id}.json"
    detail = load_ah_fixture(name)["data"]["posReceiptDetails"]
    for path in sorted(AH_FIXTURES_DIR.glob("receipts_page_*.json")):
        page = json.loads(path.read_text(encoding="utf-8"))
        for item in page["data"]["posReceiptsPage"]["posReceipts"]:
            if item["id"] == receipt_id:
                return copy.deepcopy(item), detail
    raise KeyError(f"{receipt_id} is not on any recorded list page")


def gql2_products() -> dict[int, dict[str, Any]]:
    """Return webshop id to product object from the recorded product.gql.2 responses.

    :return: Fresh copies of the product objects.
    """
    products: dict[int, dict[str, Any]] = {}
    for batch in load_ah_fixture("gql2/products_gql.json"):
        for index, webshop_id in enumerate(batch["webshop_ids"]):
            products[webshop_id] = batch["response"]["data"][f"p{index}"]
    return products
