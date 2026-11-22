"""Record real AH responses from the author's account and write them, redacted, as test fixtures.

Run from the backend directory::

    uv run python scripts/record_fixtures.py            # log in, fetch, redact, write
    uv run python scripts/record_fixtures.py --code X   # log in with a fresh browser login code
    uv run python scripts/record_fixtures.py --offline  # redact the last fetch again, no requests
    uv run python scripts/record_fixtures.py --gql2     # write only the receipt.gql.2 and
                                                        # product.gql.2 fixtures
    uv run python scripts/record_fixtures.py --gql2 --offline

The tokens live in legacy/ah_tokens.json. The stored access token is used while it stays valid
for at least an hour; otherwise the login is refreshed. The refresh token rotates, so the new
tokens are written back as soon as AH returns them. Unredacted responses are kept in
legacy/fixture_raw.json (and legacy/fixture_raw_gql2.json) so the redaction can be rerun
without asking AH again. These files are outside version control.

--gql2 fetches the receipts and products of the last plain recording again with the
receipt.gql.2 and product.gql.2 queries and writes them to tests/fixtures/ah/gql2/, with the
same fake receipt ids, so a receipt has the same id in both formats. The other fixtures stay.

Redaction: receipt ids become R0001 and up, transaction ids become sequential numbers, personal
fields are removed, every store address becomes the test address, and every date moves back by
one random whole number of weeks, so weekday and time of day stay the same. The offset is
chosen per run and not stored. The plain fixtures drop payment fields; the gql2 fixtures keep
the payment method and amount (AH sends no card data) and replace manufacturer addresses with
the test address. legacy/private_strings.txt receives the real store addresses seen, so the
fixture privacy test can look for them.
"""

import argparse
import asyncio
import json
import random
import re
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

from bonnetje.ah.client import AHAuthError, AHClient, TokenSet
from bonnetje.ah.formats import product_gql_2, receipt_gql_1, receipt_gql_2
from bonnetje.ah.queries import build_aliased_query, build_convert_query
from bonnetje.config import Settings
from bonnetje.sync.products import product_query

BACKEND_DIR = Path(__file__).resolve().parent.parent
LEGACY_DIR = BACKEND_DIR.parent / "legacy"
TOKENS_FILE = LEGACY_DIR / "ah_tokens.json"
RAW_FILE = LEGACY_DIR / "fixture_raw.json"
RAW_GQL2_FILE = LEGACY_DIR / "fixture_raw_gql2.json"
PRIVATE_STRINGS_FILE = LEGACY_DIR / "private_strings.txt"
FIXTURE_DIR = BACKEND_DIR / "tests" / "fixtures" / "ah"
GQL2_DIR = FIXTURE_DIR / "gql2"
GQL2_PRODUCT_BATCH = 25
GQL2_FIRST_PRODUCTS = 20
GQL2_SPECIAL_PRODUCTS = 6
ACCESS_TOKEN_MARGIN_SECONDS = 3600

PAGE_LIMIT = 50
MAX_DETAIL_REQUESTS = 40
MAX_FIXTURE_RECEIPTS = 12
BATCH_SIZE = 50
BULK_PRODUCT_COUNT = 10
PRODUCT_FIELDS = "id hqId title brand category salesUnitSize taxonomies { id name }"

REMOVED_KEYS = {
    "memberId",
    "bonusCardId",
    "eftReceipt",
    "loyaltyCards",
    "verifications",
    "memberships",
    "storeInfo",
    "storeAdditionalInfo",
    "footnotes",
    "payments",
}
GQL2_REMOVED_KEYS = (REMOVED_KEYS - {"payments"}) | {"giftCards"}
ADDRESS_KEYS = {"storeAddress", "address"}
TEST_ADDRESS_TEXT = "Teststraat 1, 1234AB Teststad"
TEST_ADDRESS = {
    "street": "Teststraat",
    "houseNumber": "1",
    "postalCode": "1234AB",
    "city": "Teststad",
    "countryCode": "NLD",
}
AH_RECEIPT_ID = re.compile(r"AH[0-9a-f]{20,}")
ISO_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})((?:T\d{2}:\d{2}.*)?)$")
FEATURES = ("weighed", "deposit", "deposit_quantity", "B", "BB", "negative", "other_discount")


def save_tokens(tokens: TokenSet) -> None:
    """Write the tokens to the token file, replacing it in one step.

    :param tokens: The tokens AH returned.
    """
    expires_in = int((tokens.expires_at - datetime.now(UTC)).total_seconds())
    payload = {
        "access_token": tokens.access_token,
        "refresh_token": tokens.refresh_token,
        "expires_in": expires_in,
    }
    tmp = TOKENS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(TOKENS_FILE)


def receipt_features(detail: dict[str, Any]) -> set[str]:
    """Return which interesting cases a receipt detail contains.

    :param detail: The posReceiptDetails object.
    :return: A subset of FEATURES.
    """
    found: set[str] = set()
    for line in detail.get("products") or []:
        if line.get("weight"):
            found.add("weighed")
        if line.get("deposit"):
            found.add("deposit")
            if line.get("quantity") != 1:
                found.add("deposit_quantity")
        if ((line.get("amount") or {}).get("amount") or 0) < 0:
            found.add("negative")
        for indicator in line.get("indicators") or []:
            if indicator.get("name") == "bonusDiscount":
                found.add("B")
            if indicator.get("name") == "bonusBox":
                found.add("BB")
    for discount in detail.get("discounts") or []:
        if discount.get("type") not in ("BONUS", "BBOX"):
            found.add("other_discount")
    return found


def interleave(first: list[str], second: list[str]) -> list[str]:
    """Alternate items from two lists, keeping the rest of the longer one at the end.

    :param first: Items taken first in each round.
    :param second: Items taken second in each round.
    :return: The merged list.
    """
    merged: list[str] = []
    for index in range(max(len(first), len(second))):
        merged.extend(items[index] for items in (first, second) if index < len(items))
    return merged


async def fetch(client: AHClient) -> dict[str, Any]:
    """Fetch list pages, receipt details, conversions and product data.

    :param client: A logged-in client.
    :return: The unredacted responses.
    """
    pages: dict[str, Any] = {}
    for offset in (0, PAGE_LIMIT):
        pages[str(offset)] = await client.graphql(
            receipt_gql_1.LIST_QUERY, {"offset": offset, "limit": PAGE_LIMIT}
        )
    total = pages["0"]["posReceiptsPage"]["pagination"]["totalElements"]
    last_offset = max(((total - 1) // PAGE_LIMIT) * PAGE_LIMIT, 0)
    if str(last_offset) not in pages:
        pages[str(last_offset)] = await client.graphql(
            receipt_gql_1.LIST_QUERY, {"offset": last_offset, "limit": PAGE_LIMIT}
        )
    print(f"list: {total} receipts, fetched pages at offsets {', '.join(pages)}")

    newest = [
        item["id"]
        for offset in ("0", str(PAGE_LIMIT))
        for item in pages[offset]["posReceiptsPage"]["posReceipts"]
    ]
    oldest = [item["id"] for item in pages[str(last_offset)]["posReceiptsPage"]["posReceipts"]]
    oldest.reverse()
    order = list(dict.fromkeys(interleave(oldest, newest)))

    details: dict[str, Any] = {}
    features: dict[str, list[str]] = {}
    found: set[str] = set()
    for receipt_id in order[:MAX_DETAIL_REQUESTS]:
        data = await client.graphql(receipt_gql_1.DETAIL_QUERY, {"id": receipt_id})
        details[receipt_id] = data
        receipt_found = receipt_features(data["posReceiptDetails"])
        features[receipt_id] = sorted(receipt_found)
        found |= receipt_found
        if found >= set(FEATURES):
            break
    print(f"details: fetched {len(details)}, cases found: {sorted(found)}")

    selected = choose_receipts(order[0], details, features)
    return {
        "pages": pages,
        "details": details,
        "features": features,
        "selected": selected,
        **await fetch_products(client, details, selected),
    }


async def fetch_products(
    client: AHClient, details: dict[str, Any], selected: list[str]
) -> dict[str, Any]:
    """Fetch conversions and product data for every line of the selected receipts.

    :param client: A logged-in client.
    :param details: Receipt details by receipt id.
    :param selected: The receipts whose lines to look up.
    :return: The convert, products and bulk responses.
    """
    hq_ids = sorted(
        {
            line["id"]
            for receipt_id in selected
            for line in details[receipt_id]["posReceiptDetails"]["products"] or []
            if isinstance(line.get("id"), int)
        }
    )
    convert: list[dict[str, Any]] = []
    for start in range(0, len(hq_ids), BATCH_SIZE):
        batch = hq_ids[start : start + BATCH_SIZE]
        data = await client.graphql(build_convert_query(batch))
        convert.append({"hq_ids": batch, "response": {"data": data}})
    webshop_ids = sorted(
        {
            value
            for entry in convert
            for value in entry["response"]["data"].values()
            if isinstance(value, int) and value > 0
        }
    )
    products: list[dict[str, Any]] = []
    for start in range(0, len(webshop_ids), BATCH_SIZE):
        batch = webshop_ids[start : start + BATCH_SIZE]
        query = build_aliased_query(f"product(id: {{id}}) {{ {PRODUCT_FIELDS} }}", batch, "p")
        products.append({"webshop_ids": batch, "response": {"data": await client.graphql(query)}})
    print(f"products: {len(hq_ids)} hq ids, {len(webshop_ids)} converted")

    bulk_ids = webshop_ids[:BULK_PRODUCT_COUNT]
    bulk = await client.get_json(
        "/mobile-services/product/search/v2/products", [("ids", str(i)) for i in bulk_ids]
    )
    return {
        "convert": convert,
        "products": products,
        "bulk": {"webshop_ids": bulk_ids, "response": bulk},
    }


def choose_receipts(
    oldest_id: str, details: dict[str, Any], features: dict[str, list[str]]
) -> list[str]:
    """Pick the receipts to keep: the oldest, one per case found, then others to fill up.

    :param oldest_id: The oldest receipt on the account.
    :param details: Fetched details by receipt id, in fetch order.
    :param features: The cases each fetched receipt contains.
    :return: Up to MAX_FIXTURE_RECEIPTS receipt ids.
    """
    selected = [oldest_id]
    for feature in FEATURES:
        if any(feature in features[r] for r in selected):
            continue
        match = next((r for r in details if feature in features[r]), None)
        if match is not None:
            selected.append(match)
    for receipt_id in details:
        if len(selected) >= MAX_FIXTURE_RECEIPTS:
            break
        if receipt_id not in selected:
            selected.append(receipt_id)
    return selected


class Redactor:
    """Rewrites recorded responses so they hold no personal data."""

    def __init__(self, receipt_ids: list[str], offset_days: int, *, keep_payments: bool = False):
        """Create a redactor.

        :param receipt_ids: The real receipt ids in list order; they become R0001 and up.
        :param offset_days: How many days to move every date back.
        :param keep_payments: Keep the payments list (method and amount) and drop gift cards,
            as the gql2 fixtures do; otherwise drop every payment field.
        """
        self.receipt_map = {real: f"R{n:04d}" for n, real in enumerate(receipt_ids, start=1)}
        self.offset = timedelta(days=offset_days)
        self.transaction_ids: dict[Any, int] = {}
        self.keep_payments = keep_payments
        self.removed_keys = GQL2_REMOVED_KEYS if keep_payments else REMOVED_KEYS

    def receipt_id(self, real: str) -> str:
        """Return the stable fake id for a real receipt id.

        :param real: The receipt id AH uses.
        :return: An id like R0001.
        """
        if real not in self.receipt_map:
            self.receipt_map[real] = f"R{len(self.receipt_map) + 1:04d}"
        return self.receipt_map[real]

    def redact(self, value: Any) -> Any:
        """Return a redacted copy of a JSON value.

        :param value: Any decoded JSON.
        :return: The redacted copy.
        """
        if isinstance(value, dict):
            result: dict[str, Any] = {}
            for key, item in value.items():
                if key in self.removed_keys:
                    continue
                if not self.keep_payments and "payment" in key.lower():
                    continue
                if key in ADDRESS_KEYS and isinstance(item, dict):
                    result[key] = dict(TEST_ADDRESS)
                elif key == "contact" and isinstance(item, dict):
                    result[key] = self.redact(item)
                    if isinstance(item.get("address"), str):
                        result[key]["address"] = TEST_ADDRESS_TEXT
                elif key == "transactionId" and item is not None:
                    number = self.transaction_ids.setdefault(item, len(self.transaction_ids) + 1)
                    result[key] = str(number) if isinstance(item, str) else number
                else:
                    result[key] = self.redact(item)
            return result
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, str):
            return self.redact_string(value)
        return value

    def redact_string(self, value: str) -> str:
        """Replace receipt ids and shift dates in one string.

        :param value: A string from a response.
        :return: The redacted string.
        """
        if value in self.receipt_map:
            return self.receipt_map[value]
        match = ISO_DATE.match(value)
        if match:
            shifted = date.fromisoformat(match.group(1)) - self.offset
            return shifted.isoformat() + match.group(2)
        return AH_RECEIPT_ID.sub(lambda m: self.receipt_id(m.group(0)), value)


def store_strings(raw: dict[str, Any]) -> set[str]:
    """Collect the real store address parts seen in the responses.

    :param raw: The unredacted responses.
    :return: Streets, street with number, postcodes and cities.
    """
    addresses: list[dict[str, Any]] = []
    for page in raw["pages"].values():
        addresses.extend(
            item.get("storeAddress") or {} for item in page["posReceiptsPage"]["posReceipts"]
        )
    for data in raw["details"].values():
        addresses.append(data["posReceiptDetails"].get("address") or {})
    found: set[str] = set()
    for address in addresses:
        street = address.get("street")
        number = address.get("houseNumber")
        postcode = address.get("postalCode")
        city = address.get("city")
        if street:
            found.add(street)
            if number:
                found.add(f"{street} {number}")
        if postcode:
            compact = postcode.replace(" ", "")
            found.add(compact)
            found.add(f"{compact[:4]} {compact[4:]}")
        if city:
            found.add(city)
    found.discard(TEST_ADDRESS["postalCode"])
    return found


def update_private_strings(strings: set[str]) -> list[str]:
    """Add strings to the private strings file, keeping the lines already there.

    :param strings: Strings that must never appear in fixtures.
    :return: Every line in the file afterwards.
    """
    existing: list[str] = []
    if PRIVATE_STRINGS_FILE.exists():
        existing = [
            line.strip()
            for line in PRIVATE_STRINGS_FILE.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    lines = existing + sorted(strings - set(existing))
    PRIVATE_STRINGS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lines


def build_fixtures(raw: dict[str, Any]) -> dict[str, Any]:
    """Redact the recorded responses and lay them out as fixture files.

    :param raw: The unredacted responses.
    :return: File name to JSON content.
    """
    list_ids = [
        item["id"]
        for offset in sorted(raw["pages"], key=int)
        for item in raw["pages"][offset]["posReceiptsPage"]["posReceipts"]
    ]
    redactor = Redactor(list_ids, offset_days=7 * random.randint(15, 57))
    files: dict[str, Any] = {}
    for offset in sorted(raw["pages"], key=int):
        files[f"receipts_page_{int(offset):03d}.json"] = redactor.redact(
            {"data": raw["pages"][offset]}
        )
    for receipt_id in raw["selected"]:
        name = redactor.receipt_id(receipt_id)
        files[f"receipt_{name}.json"] = redactor.redact({"data": raw["details"][receipt_id]})
    files["product_convert.json"] = redactor.redact(raw["convert"])
    files["products_gql.json"] = redactor.redact(raw["products"])
    files["products_bulk.json"] = redactor.redact(raw["bulk"])
    return files


def convert_order(raw: dict[str, Any]) -> list[int]:
    """Return the webshop ids of a plain recording in the order of its conversions.

    :param raw: The unredacted plain recording.
    :return: Each converted webshop id once, in hq id order of the conversions.
    """
    order: list[int] = []
    for batch in raw["convert"]:
        for index, _hq_id in enumerate(batch["hq_ids"]):
            value = batch["response"]["data"].get(f"c{index}")
            if isinstance(value, int) and value > 0 and value not in order:
                order.append(value)
    return order


async def fetch_gql2(client: AHClient, raw: dict[str, Any]) -> dict[str, Any]:
    """Fetch the selected receipts and the products of a plain recording in the gql2 formats.

    :param client: A logged-in client.
    :param raw: The unredacted plain recording.
    :return: The details by receipt id and the products by webshop id, unredacted.
    """
    details: dict[str, Any] = {}
    for receipt_id in raw["selected"]:
        details[receipt_id] = await client.graphql(receipt_gql_2.DETAIL_QUERY, {"id": receipt_id})
    webshop_ids = convert_order(raw)
    products: dict[str, Any] = {}
    for start in range(0, len(webshop_ids), GQL2_PRODUCT_BATCH):
        batch = webshop_ids[start : start + GQL2_PRODUCT_BATCH]
        data = await client.graphql(product_query(product_gql_2.FORMAT_ID, batch))
        for index, webshop_id in enumerate(batch):
            products[str(webshop_id)] = data.get(f"p{index}")
    print(f"gql2: {len(details)} receipt details, {len(products)} products")
    return {"details": details, "products": products}


def _special(product: Any) -> set[str]:
    """Return which price cases a product shows."""
    if not isinstance(product, dict):
        return set()
    found: set[str] = set()
    price_v2 = product.get("priceV2") or {}
    discount = price_v2.get("discount") or {}
    if discount.get("promotionType"):
        found.add(f"offer {discount['promotionType']}")
    for tier in (price_v2.get("promotionLabel") or {}).get("tiers") or []:
        found.add(f"mechanism {tier.get('mechanism')}")
    if price_v2.get("unitInfo") is None and (product.get("price") or {}).get("unitInfo"):
        found.add("unit price only in price")
    if product.get("tradeItem") is None:
        found.add("no trade item")
    return found


def choose_gql2_products(raw: dict[str, Any], products: dict[str, Any]) -> list[int]:
    """Pick the products to keep: the first converted ones, then one per price case.

    :param raw: The unredacted plain recording.
    :param products: The gql2 products by webshop id.
    :return: Webshop ids, in conversion order.
    """
    order = [w for w in convert_order(raw) if isinstance(products.get(str(w)), dict)]
    chosen = order[:GQL2_FIRST_PRODUCTS]
    seen = set().union(*(_special(products[str(w)]) for w in chosen))
    extra: list[int] = []
    for webshop_id in order[GQL2_FIRST_PRODUCTS:]:
        cases = _special(products[str(webshop_id)]) - seen
        if cases and len(extra) < GQL2_SPECIAL_PRODUCTS:
            extra.append(webshop_id)
            seen |= cases
    return chosen + extra


def build_gql2_fixtures(raw: dict[str, Any], raw_gql2: dict[str, Any]) -> dict[str, Any]:
    """Redact the gql2 responses with the plain recording's receipt ids and lay them out.

    :param raw: The unredacted plain recording, which fixes the fake receipt ids.
    :param raw_gql2: The unredacted gql2 responses.
    :return: File name, relative to the gql2 fixture folder, to JSON content.
    """
    list_ids = [
        item["id"]
        for offset in sorted(raw["pages"], key=int)
        for item in raw["pages"][offset]["posReceiptsPage"]["posReceipts"]
    ]
    redactor = Redactor(list_ids, offset_days=7 * random.randint(15, 57), keep_payments=True)
    files: dict[str, Any] = {}
    for receipt_id, data in raw_gql2["details"].items():
        files[f"receipt_{redactor.receipt_id(receipt_id)}.json"] = redactor.redact({"data": data})
    chosen = choose_gql2_products(raw, raw_gql2["products"])
    data = {f"p{index}": raw_gql2["products"][str(w)] for index, w in enumerate(chosen)}
    files["products_gql.json"] = redactor.redact(
        [{"webshop_ids": chosen, "response": {"data": data}}]
    )
    return files


def check_clean(files: dict[str, Any], forbidden: list[str]) -> None:
    """Stop the script if any forbidden string survived the redaction.

    A forbidden string counts as a whole word in any letter case, so a city name matches the
    upper-case receipt text but not a longer word in a product title that starts with it.

    :param files: File name to JSON content.
    :param forbidden: Tokens and private strings.
    :raises SystemExit: If a forbidden string is found.
    """
    patterns = [re.compile(rf"(?<!\w){re.escape(s)}(?!\w)", re.IGNORECASE) for s in forbidden if s]
    for name, content in files.items():
        text = json.dumps(content, ensure_ascii=False)
        if any(pattern.search(text) for pattern in patterns):
            raise SystemExit(f"{name} still contains a private string; nothing written")
        if AH_RECEIPT_ID.search(text):
            raise SystemExit(f"{name} still contains an AH receipt id; nothing written")
        if '"memberId"' in text or '"bonusCardId"' in text:
            raise SystemExit(f"{name} still contains a member or card id; nothing written")


def stored_access_token() -> str | None:
    """Return the stored access token while it stays valid for at least an hour.

    The token file records expires_in at the time it was written, so the expiry is the file's
    modification time plus expires_in.

    :return: The access token, or None when it is missing or about to expire.
    """
    if not TOKENS_FILE.exists():
        return None
    stored = json.loads(TOKENS_FILE.read_text(encoding="utf-8"))
    expires_at = TOKENS_FILE.stat().st_mtime + float(stored.get("expires_in") or 0)
    if expires_at - time.time() < ACCESS_TOKEN_MARGIN_SECONDS:
        return None
    return stored.get("access_token") or None


async def login(code: str | None) -> AHClient:
    """Return a logged-in client, saving rotated tokens first.

    :param code: A browser login code, or None to use the stored tokens.
    :return: A logged-in client.
    :raises SystemExit: If the stored login has expired.
    """
    settings = Settings(
        database_url="unused",
        session_secret="unused" * 8,
        token_encryption_key=Fernet.generate_key().decode(),
        ah_requests_per_second=1.0,
    )
    client = AHClient(settings)
    if not code and (access_token := stored_access_token()) is not None:
        client.access_token = access_token
        return client
    try:
        if code:
            tokens = await client.exchange_code(code)
        else:
            stored = json.loads(TOKENS_FILE.read_text(encoding="utf-8"))
            tokens = await client.refresh(stored["refresh_token"])
    except AHAuthError:
        await client.aclose()
        raise SystemExit(
            "AH login expired: do the browser login and run with --code <code>"
        ) from None
    save_tokens(tokens)
    client.access_token = tokens.access_token
    return client


async def record_gql2(code: str | None, offline: bool) -> None:
    """Fetch or reload the gql2 responses and write the gql2 fixtures.

    :param code: A browser login code, or None to use the stored tokens.
    :param offline: Reuse the last gql2 fetch instead of asking AH.
    """
    raw = json.loads(RAW_FILE.read_text(encoding="utf-8"))
    if offline:
        raw_gql2 = json.loads(RAW_GQL2_FILE.read_text(encoding="utf-8"))
    else:
        client = await login(code)
        try:
            raw_gql2 = await fetch_gql2(client, raw)
        finally:
            await client.aclose()
        RAW_GQL2_FILE.write_text(
            json.dumps(raw_gql2, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    private = update_private_strings(store_strings(raw))
    stored = json.loads(TOKENS_FILE.read_text(encoding="utf-8"))
    files = build_gql2_fixtures(raw, raw_gql2)
    check_clean(files, private + [stored["access_token"], stored["refresh_token"]])
    GQL2_DIR.mkdir(parents=True, exist_ok=True)
    for old in GQL2_DIR.glob("*.json"):
        old.unlink()
    for name, content in files.items():
        (GQL2_DIR / name).write_text(
            json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(f"wrote {len(files)} fixture files to {GQL2_DIR}")


async def main() -> None:
    """Parse arguments, fetch or reload the responses, and write the fixtures."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--code", help="authorization code from a fresh browser login")
    parser.add_argument("--offline", action="store_true", help="reuse the last fetch")
    parser.add_argument("--gql2", action="store_true", help="write the gql2 fixtures only")
    args = parser.parse_args()

    if args.gql2:
        await record_gql2(args.code, args.offline)
        return
    if args.offline:
        raw = json.loads(RAW_FILE.read_text(encoding="utf-8"))
    else:
        client = await login(args.code)
        try:
            raw = await fetch(client)
        finally:
            await client.aclose()
        RAW_FILE.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")

    private = update_private_strings(store_strings(raw))
    stored = json.loads(TOKENS_FILE.read_text(encoding="utf-8"))
    files = build_fixtures(raw)
    check_clean(files, private + [stored["access_token"], stored["refresh_token"]])

    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    for old in FIXTURE_DIR.glob("*.json"):
        old.unlink()
    for name, content in files.items():
        (FIXTURE_DIR / name).write_text(
            json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(f"wrote {len(files)} fixture files to {FIXTURE_DIR}")
    for name, content in files.items():
        if name.startswith("receipt_R"):
            cases = receipt_features(content["data"]["posReceiptDetails"])
            print(f"  {name}: {', '.join(sorted(cases)) or '-'}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
