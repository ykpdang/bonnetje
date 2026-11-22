"""Receipts excluded from statistics: every statistic ignores them, lists still show them.

Two users get the same receipts, and one of them also an extra receipt. With the extra
receipt excluded, every statistic must give the first user the same answer as the second;
with it counted, the answers must differ, so each check can fail.
"""

import csv
import io
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import _line, _new_id, _path, _product, _receipt, _user_id

from bonnetje.periods import AMSTERDAM, period_for

PRODUCTS = 10
REGULAR_MONTHS = 14


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


def _today() -> date:
    return datetime.now(AMSTERDAM).date()


def _months_back(day: date, months: int) -> date:
    """Return the 3rd of the month some months before day's month."""
    index = day.year * 12 + day.month - 1 - months
    return date(index // 12, index % 12 + 1, 3)


def _at(day: date) -> datetime:
    return datetime.combine(day, time(10), AMSTERDAM).astimezone(UTC)


async def _shop(
    owner: asyncpg.Connection,
    user_id: UUID,
    day: date,
    products: list[int],
    *,
    price: int,
    deposit: int = 0,
    bonus: int = 0,
) -> int:
    """Store a receipt of one item of each product, with an optional bonus and deposit."""
    total = len(products) * price + deposit - bonus
    receipt_id = await _receipt(owner, user_id, _at(day), total=total, discount_total=bonus)
    for line_no, hq_id in enumerate(products, start=1):
        first = line_no == 1
        await _line(
            owner,
            receipt_id,
            user_id,
            hq_id,
            line_no=line_no,
            amount=price,
            deposit=deposit if first else 0,
            flag="B" if first and bonus else None,
            share=-bonus if first else 0,
        )
    if bonus:
        await owner.execute(
            "insert into receipt_discount (receipt_id, user_id, type, name, amount_cents)"
            " values ($1, $2, 'BONUS', 'AH MELK', $3)",
            receipt_id,
            user_id,
            -bonus,
        )
    return receipt_id


async def _products(owner: asyncpg.Connection) -> tuple[list[int], int]:
    """Make the regular products and one product bought twice; return their hq ids."""
    regular = [(await _product(owner, _path(), f"Product {n}"))[0] for n in range(PRODUCTS)]
    rare = (await _product(owner, _path(), "Rare product"))[0]
    return regular, rare


async def _seed(
    owner: asyncpg.Connection, user_id: UUID, regular: list[int], rare: int, *, extra: bool
) -> int | None:
    """Store a year and more of monthly receipts and, when asked, a big receipt today.

    Last month's prices are higher, so the median price of recent months moves when the big
    receipt counts.

    :return: The big receipt, or None.
    """
    today = _today()
    for months in range(1, REGULAR_MONTHS + 1):
        bought = regular + [rare] if months <= 2 else regular
        price = 400 if months == 1 else 200
        await _shop(owner, user_id, _months_back(today, months), bought, price=price)
    if not extra:
        return None
    return await _shop(owner, user_id, today, regular + [rare], price=3000, deposit=25, bonus=150)


@pytest.fixture
async def twins(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> tuple[httpx.AsyncClient, httpx.AsyncClient, int, int]:
    """Two users with the same receipts; the first also has a big receipt today.

    :return: The first user's client, the second user's client, the big receipt and the hq id
        of a regular product.
    """
    with_extra, without = await make_api_client("With"), await make_api_client("Without")
    regular, rare = await _products(owner)
    extra = await _seed(owner, await _user_id(with_extra), regular, rare, extra=True)
    await _seed(owner, await _user_id(without), regular, rare, extra=False)
    assert extra is not None
    return with_extra, without, extra, regular[0]


async def _webshop_id(owner: asyncpg.Connection, hq_id: int) -> int:
    webshop_id = await owner.fetchval("select webshop_id from product where hq_id = $1", hq_id)
    assert webshop_id is not None
    return webshop_id


def _month() -> dict[str, str]:
    month = period_for("month", _today())
    return {"from": month.start.isoformat(), "to": month.end.isoformat()}


def _statistics() -> dict[str, tuple[str, dict[str, Any], Callable[[Any], Any]]]:
    """The statistic endpoints, their parameters and the part of the answer to compare."""
    today = _today().isoformat()

    def whole(body: Any) -> Any:
        return body

    return {
        "lines": ("/api/lines", _month(), len),
        # The overview's totals and the heatmap add up these receipts.
        "receipts": ("/api/receipts", _month(), len),
        "pace": ("/api/budgets/pace", {"date": today}, whole),
        "findings": ("/api/anomalies", {"period": "month", "date": today}, whole),
        "inflation": ("/api/inflation", {"period": "month", "date": today}, whole),
        "savings": ("/api/savings", _month(), whole),
        "year review": ("/api/year-review", {"year": str(_today().year)}, whole),
        "deposits": ("/api/deposits", _month(), whole),
        "staple offers": ("/api/offers", {}, whole),
        # The product list and a product's purchases still show an excluded receipt, but
        # what they total must not count it.
        "products": (
            "/api/products",
            {},
            lambda body: [
                (i["webshop_id"], i["spent_cents"], i["times_bought"]) for i in body["items"]
            ],
        ),
        "basket now": ("/api/basket-now", {"period": "month", "date": today}, whole),
    }


async def _answers(
    client: httpx.AsyncClient, statistics: dict[str, tuple[str, dict[str, Any], Callable]]
) -> dict[str, Any]:
    found = {}
    for name, (path, params, part) in statistics.items():
        response = await client.get(path, params={"scope": "me", **params})
        assert response.status_code == 200, (name, response.text)
        found[name] = part(response.json())
    return found


async def test_every_statistic_ignores_an_excluded_receipt(
    twins: tuple[httpx.AsyncClient, httpx.AsyncClient, int, int], owner: asyncpg.Connection
) -> None:
    with_extra, without, extra, _ = twins
    statistics = _statistics()
    expected = await _answers(without, statistics)

    counted = await _answers(with_extra, statistics)
    for name in statistics:
        assert counted[name] != expected[name], f"{name} does not see the big receipt"

    response = await with_extra.patch(f"/api/receipts/{extra}", json={"excluded": True})
    assert response.status_code == 200, response.text
    excluded = await _answers(with_extra, statistics)
    for name in statistics:
        assert excluded[name] == expected[name], f"{name} counts an excluded receipt"


async def test_the_year_review_also_ignores_last_years_excluded_receipt(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client = await make_api_client()
    user_id = await _user_id(client)
    regular, _ = await _products(owner)
    last_year = date(_today().year - 1, 6, 3)
    await _shop(owner, user_id, last_year, regular, price=200)
    other = await _shop(owner, user_id, last_year, regular, price=900)
    year = {"scope": "me", "year": str(_today().year)}
    before = (await client.get("/api/year-review", params=year)).json()

    await client.patch(f"/api/receipts/{other}", json={"excluded": True})

    after = (await client.get("/api/year-review", params=year)).json()
    assert before["previous"]["total_cents"] == PRODUCTS * 1100
    assert after["previous"]["total_cents"] == PRODUCTS * 200
    last = (await client.get("/api/year-review", params={**year, "year": last_year.year})).json()
    assert last["total_cents"] == PRODUCTS * 200


async def test_lists_and_exports_still_show_an_excluded_receipt(
    twins: tuple[httpx.AsyncClient, httpx.AsyncClient, int, int],
) -> None:
    client, _, extra, _ = twins
    await client.patch(f"/api/receipts/{extra}", json={"excluded": True, "tags": ["not ours"]})
    month = {"scope": "me", **_month()}

    # Left out unless asked for, like everywhere else.
    assert (await client.get("/api/receipts", params=month)).json() == []
    listed = (await client.get("/api/receipts", params={**month, "excluded": "include"})).json()
    assert [(r["id"], r["excluded"], r["tags"]) for r in listed] == [(extra, True, ["not ours"])]
    only = (await client.get("/api/receipts", params={**month, "excluded": "only"})).json()
    assert [r["id"] for r in only] == [extra]
    bad = await client.get("/api/receipts", params={**month, "excluded": "maybe"})
    assert bad.status_code == 422

    detail = (await client.get(f"/api/receipts/{extra}")).json()
    assert detail["excluded"] is True
    assert detail["tags"] == ["not ours"]
    assert len(detail["lines"]) == PRODUCTS + 1
    assert all(line["excluded"] for line in detail["lines"])

    response = await client.get("/api/export.csv", params=month)
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert len(rows) == PRODUCTS + 1
    assert {row["excluded"] for row in rows} == {"yes"}


async def test_counted_lines_say_so_in_the_export(
    twins: tuple[httpx.AsyncClient, httpx.AsyncClient, int, int],
) -> None:
    client = twins[0]
    previous = period_for("month", _today().replace(day=1) - timedelta(days=1))
    params = {"scope": "me", "from": previous.start.isoformat(), "to": previous.end.isoformat()}

    response = await client.get("/api/export.csv", params=params)

    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows
    assert {row["excluded"] for row in rows} == {"no"}


async def test_household_statistics_ignore_a_members_excluded_receipt(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer, partner = await make_api_client("Viewer"), await make_api_client("Partner")
    viewer_id, partner_id = await _user_id(viewer), await _user_id(partner)
    household = await owner.fetchval(
        "insert into household (name, created_by) values ('Thuis', $1) returning id", viewer_id
    )
    await owner.execute(
        "insert into household_member (household_id, user_id, role)"
        " values ($1, $2, 'owner'), ($1, $3, 'member')",
        household,
        viewer_id,
        partner_id,
    )
    hq_id = _new_id()
    today = _today()
    await _shop(owner, viewer_id, today, [hq_id], price=500)
    theirs = await _shop(owner, partner_id, today, [hq_id], price=700)
    params = {"scope": f"household:{household}", **_month()}

    await partner.patch(f"/api/receipts/{theirs}", json={"excluded": True})

    lines = (await viewer.get("/api/lines", params=params)).json()
    assert [line["amount_cents"] for line in lines] == [500]
    savings = (await viewer.get("/api/savings", params=params)).json()
    assert savings["spent_cents"] == 500
    listed = (await viewer.get("/api/receipts", params={**params, "excluded": "only"})).json()
    assert [(r["id"], r["excluded"]) for r in listed] == [(theirs, True)]


async def test_the_product_pages_list_excluded_purchases_but_total_only_counted_ones(
    twins: tuple[httpx.AsyncClient, httpx.AsyncClient, int, int], owner: asyncpg.Connection
) -> None:
    client, _, extra, hq_id = twins
    webshop_id = await _webshop_id(owner, hq_id)
    await client.patch(f"/api/receipts/{extra}", json={"excluded": True})

    purchases = (await client.get(f"/api/products/{webshop_id}", params={"scope": "me"})).json()[
        "purchases"
    ]
    assert len(purchases) == REGULAR_MONTHS + 1
    assert [p["receipt_id"] for p in purchases if p["excluded"]] == [extra]

    items = (await client.get("/api/products", params={"scope": "me"})).json()["items"]
    row = next(i for i in items if i["webshop_id"] == webshop_id)
    assert (row["times_bought"], row["excluded_times"]) == (REGULAR_MONTHS, 1)
    assert row["spent_cents"] == 200 * (REGULAR_MONTHS - 1) + 400
    assert row["last_bought_at"].startswith(_today().isoformat())


async def test_a_product_bought_only_on_an_excluded_receipt_is_still_listed(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client = await make_api_client()
    user_id = await _user_id(client)
    _, rare = await _products(owner)
    party = await _shop(owner, user_id, _today(), [rare], price=700)
    await client.patch(f"/api/receipts/{party}", json={"excluded": True})

    items = (await client.get("/api/products", params={"scope": "me", "q": "Rare"})).json()["items"]

    assert [(i["spent_cents"], i["times_bought"], i["excluded_times"]) for i in items] == [
        (0, 0, 1)
    ]
    detail = (
        await client.get(f"/api/products/{await _webshop_id(owner, rare)}", params={"scope": "me"})
    ).json()
    assert [(p["receipt_id"], p["excluded"]) for p in detail["purchases"]] == [(party, True)]


async def test_an_excluded_first_receipt_does_not_start_the_history(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    """Three regular months and a big receipt today; the first user also has an old one."""
    with_old, without = await make_api_client("With"), await make_api_client("Without")
    regular, _ = await _products(owner)
    for client in (with_old, without):
        user_id = await _user_id(client)
        for months in (1, 2, 3):
            await _shop(owner, user_id, _months_back(_today(), months), regular, price=200)
        await _shop(owner, user_id, _today(), regular, price=3000)
    old_user = await _user_id(with_old)
    old = await _shop(owner, old_user, _months_back(_today(), 9), regular, price=200)
    await with_old.patch(f"/api/receipts/{old}", json={"excluded": True})

    today = _today().isoformat()
    for path, params in (
        ("/api/anomalies", {"period": "month", "date": today}),
        ("/api/budgets/pace", {"date": today}),
    ):
        asked = {"scope": "me", **params}
        first = (await with_old.get(path, params=asked)).json()
        second = (await without.get(path, params=asked)).json()
        assert first == second, path


async def test_a_scope_with_only_excluded_receipts_has_no_findings(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    client = await make_api_client()
    regular, _ = await _products(owner)
    only = await _shop(owner, await _user_id(client), _months_back(_today(), 2), regular, price=200)
    await client.patch(f"/api/receipts/{only}", json={"excluded": True})

    response = await client.get(
        "/api/anomalies", params={"scope": "me", "period": "month", "date": _today().isoformat()}
    )

    assert response.json() == []
