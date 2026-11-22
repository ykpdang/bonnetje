"""The CSV export."""

import csv
import io
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from test_api_data import _household, _line, _new_id, _path, _product, _receipt, _user_id

from bonnetje.api import schemas
from bonnetje.export import COLUMNS, lines_to_csv

EXPECTED_COLUMNS = [
    "date",
    "receipt_id",
    "member",
    "receipt_text",
    "product",
    "category_path",
    "group",
    "quantity",
    "weight",
    "unit_price",
    "amount",
    "discount_share",
    "net_amount",
    "excluded",
]
PARAMS = {"from": "2026-11-21", "to": "2026-11-21"}


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection as the table owner, for seeding data past row-level security."""
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


def _make_line(user_id: UUID | None = None, **changes: object) -> schemas.Line:
    values: dict[str, object] = {
        "id": 1,
        "receipt_id": 7,
        "user_id": user_id or uuid4(),
        "purchased_at": datetime(2026, 11, 21, 23, 30, tzinfo=UTC),
        "hq_id": 1,
        "webshop_id": 2,
        "name": "AH MELK",
        "title": "AH Halfvolle melk",
        "image_url": None,
        "quantity": 1.0,
        "weight_amount": None,
        "weight_unit": None,
        "unit_price_cents": None,
        "amount_cents": 2780,
        "sales_unit_size": None,
        "discount_share_cents": -48,
        "net_cents": 2732,
        "deposit_cents": 0,
        "discount_flag": None,
        "category_path": [
            schemas.CategoryNode(id=1, name="Groente, aardappelen"),
            schemas.CategoryNode(id=2, name="Paprika"),
        ],
        "group": schemas.LineGroup(key="ah:1", kind="ah", name="Groente", color=None, rest=False),
        "drill_path": [],
    }
    values.update(changes)
    return schemas.Line.model_validate(values)


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def test_csv_header() -> None:
    assert _rows(lines_to_csv([], None)) == [EXPECTED_COLUMNS]
    assert COLUMNS == EXPECTED_COLUMNS


def test_csv_money_dot_decimal() -> None:
    [_, row] = _rows(lines_to_csv([_make_line(unit_price_cents=5)], None))
    cells = dict(zip(EXPECTED_COLUMNS, row, strict=True))
    assert cells["amount"] == "27.80"
    assert cells["discount_share"] == "-0.48"
    assert cells["net_amount"] == "27.32"
    assert cells["unit_price"] == "0.05"


def test_csv_says_whether_a_line_is_excluded() -> None:
    [_, counted, excluded] = _rows(lines_to_csv([_make_line(), _make_line(excluded=True)], None))
    index = EXPECTED_COLUMNS.index("excluded")
    assert (counted[index], excluded[index]) == ("no", "yes")


def test_csv_plain_cells() -> None:
    line = _make_line(quantity=2.0, weight_amount=0.758, weight_unit="KG")
    [_, row] = _rows(lines_to_csv([line], None))
    cells = dict(zip(EXPECTED_COLUMNS, row, strict=True))
    # 23:30 UTC is already the next day in Amsterdam.
    assert cells["date"] == "2026-11-22"
    assert cells["quantity"] == "2"
    assert cells["weight"] == "0.758"
    # The shelf price of a weighed line is per kg: 27.80 / 0.758 kg.
    assert cells["unit_price"] == "36.68"
    assert cells["group"] == "Groente"


def test_csv_unit_price_is_the_shelf_price() -> None:
    lines = [
        _make_line(),
        _make_line(quantity=2.0, unit_price_cents=279, amount_cents=558),
        _make_line(quantity=3.0, amount_cents=600),
    ]
    rows = _rows(lines_to_csv(lines, None))[1:]
    index = EXPECTED_COLUMNS.index("unit_price")
    assert [row[index] for row in rows] == ["27.80", "2.79", "2.00"]


def test_csv_group_rest_and_empty_weight() -> None:
    group = schemas.LineGroup(key="ah:1", kind="ah", name="Zuivel", color=None, rest=True)
    [_, row] = _rows(lines_to_csv([_make_line(group=group)], None))
    cells = dict(zip(EXPECTED_COLUMNS, row, strict=True))
    assert cells["group"] == "Zuivel (rest)"
    assert cells["weight"] == ""


def test_csv_path_joined_and_quoted() -> None:
    text = lines_to_csv([_make_line()], None)
    assert '"Groente, aardappelen > Paprika"' in text
    [_, row] = _rows(text)
    assert row[EXPECTED_COLUMNS.index("category_path")] == "Groente, aardappelen > Paprika"


def test_csv_member_only_when_given() -> None:
    user_id = uuid4()
    line = _make_line(user_id)
    [_, without] = _rows(lines_to_csv([line], None))
    [_, with_names] = _rows(lines_to_csv([line], {user_id: "Anna"}))
    assert without[EXPECTED_COLUMNS.index("member")] == ""
    assert with_names[EXPECTED_COLUMNS.index("member")] == "Anna"


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
def test_csv_formula_cells_are_neutralised(start: str) -> None:
    user_id = uuid4()
    evil = f"{start}cmd|' /C calc'!A0"
    group = schemas.LineGroup(key="g", kind="group", name=evil, color=None, rest=False)
    line = _make_line(
        user_id,
        name=evil,
        title=evil,
        group=group,
        category_path=[schemas.CategoryNode(id=1, name=evil)],
    )
    [_, row] = _rows(lines_to_csv([line], {user_id: evil}))
    cells = dict(zip(EXPECTED_COLUMNS, row, strict=True))
    for column in ("member", "receipt_text", "product", "category_path", "group"):
        assert cells[column] == f"'{evil}"
    # Numbers stay numbers.
    assert cells["discount_share"] == "-0.48"


async def test_csv_content_disposition(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get(
        "/api/export.csv", params={"scope": "me", "from": "2026-11-01", "to": "2026-11-30"}
    )
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        'attachment; filename="bonnetje-2026-11-01-2026-11-30.csv"'
    )
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.content.startswith("\ufeff".encode())


async def test_export_me_has_no_member(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    user_id = await _user_id(api_client)
    hq_id, _ = await _product(owner, _path())
    receipt_id = await _receipt(owner, user_id, datetime(2026, 11, 21, 12, tzinfo=UTC))
    await _line(owner, receipt_id, user_id, hq_id, amount=2780, share=-48)

    response = await api_client.get("/api/export.csv", params={"scope": "me", **PARAMS})
    [header, row] = _rows(response.content.decode("utf-8-sig"))
    assert header == EXPECTED_COLUMNS
    cells = dict(zip(header, row, strict=True))
    assert cells["member"] == ""
    assert cells["date"] == "2026-11-21"
    assert cells["receipt_id"] == str(receipt_id)
    assert cells["product"] == "AH Halfvolle melk"
    assert cells["category_path"] == "Zuivel, eieren > Melk > Halfvolle melk"
    assert cells["group"] == "Zuivel, eieren"
    assert cells["amount"] == "27.80"
    assert cells["net_amount"] == "27.32"


async def test_export_household_names_members(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    viewer = await make_api_client("Viewer")
    buyer = await make_api_client("Buyer")
    viewer_id, buyer_id = await _user_id(viewer), await _user_id(buyer)
    household_id = await _household(owner, viewer_id, buyer_id)
    hq_id = _new_id()
    receipt_id = await _receipt(owner, buyer_id, datetime(2026, 11, 21, 9, tzinfo=UTC))
    await _line(owner, receipt_id, buyer_id, hq_id)

    response = await viewer.get(
        "/api/export.csv", params={"scope": f"household:{household_id}", **PARAMS}
    )
    [header, row] = _rows(response.content.decode("utf-8-sig"))
    cells = dict(zip(header, row, strict=True))
    assert cells["member"] == "Buyer"
    assert cells["group"] == "Unknown"


async def test_export_unknown_household_is_404(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get(
        "/api/export.csv", params={"scope": f"household:{uuid4()}", **PARAMS}
    )
    assert response.status_code == 404
