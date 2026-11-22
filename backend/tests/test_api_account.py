"""Exporting and deleting an account, through the API."""

import asyncio
import io
import json
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from conftest import ClientFactory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_api_data import _group, _household, _line, _path, _product, _receipt, _user_id

from bonnetje import account_export
from bonnetje.db.engine import user_session

AT = datetime(2026, 11, 21, 12, tzinfo=UTC)


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    yield conn
    await conn.close()


async def _seed(owner: asyncpg.Connection, user: UUID) -> dict[str, Any]:
    """Give a user one of everything. Return the ids that tests look for."""
    path = _path()
    hq_id, webshop_id = await _product(owner, path)
    group = await _group(owner, user, "Snacks", "#ff0000", [path[0][0]])
    receipt = await _receipt(owner, user, AT, total=450, discount_total=50)
    await _line(owner, receipt, user, hq_id, name="MELK", amount=450)
    await owner.execute(
        "insert into receipt_discount (receipt_id, user_id, type, name, amount_cents)"
        " values ($1, $2, 'BONUS', 'Bonus melk', -50)",
        receipt,
        user,
    )
    await owner.execute(
        "insert into line_override (user_id, hq_id, category_group_id) values ($1, $2, $3)",
        user,
        hq_id,
        group,
    )
    await owner.execute(
        "insert into budget (user_id, category_key, amount_cents) values ($1, null, 40000)", user
    )
    await owner.execute(
        "insert into ah_account (user_id, access_token_enc, refresh_token_enc, member_id)"
        " values ($1, 'ACCESS-SECRET', 'REFRESH-SECRET', 'm-1')",
        user,
    )
    await owner.execute(
        "insert into notification_setting (user_id) values ($1)",
        user,
    )
    await owner.execute(
        "insert into notification_target (user_id, url_enc, kind)"
        " values ($1, 'URL-SECRET-ENC', 'ntfy')",
        user,
    )
    await owner.execute("insert into sync_job (user_id, state) values ($1, 'done')", user)
    await owner.execute(
        "insert into hidden_alternative (user_id, webshop_id, alternative_webshop_id)"
        " values ($1, $2, 7)",
        user,
        webshop_id,
    )
    await owner.execute(
        "insert into overview_layout (user_id, layout) values ($1, $2::jsonb)",
        user,
        json.dumps({"version": 1, "widgets": [{"id": "summary", "visible": True}]}),
    )
    return {"hq_id": hq_id, "webshop_id": webshop_id, "group": group, "receipt": receipt}


def _unzip(content: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert archive.testzip() is None
        return {name: archive.read(name) for name in archive.namelist()}


async def _export(client: httpx.AsyncClient) -> dict[str, bytes]:
    response = await client.get("/api/account/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    return _unzip(response.content)


async def test_export_has_all_of_the_users_data(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    ids = await _seed(owner, me)
    household = await _household(owner, me)

    files = await _export(api_client)

    assert set(files) == {
        "account.json",
        "receipts.json",
        "personal_prices.json",
        "groups.json",
        "overrides.json",
        "hidden_alternatives.json",
        "budgets.json",
        "households.json",
        "notifications.json",
        "overview_layout.json",
        "lines.csv",
    }
    layout = json.loads(files["overview_layout.json"])
    assert layout["layout"]["widgets"] == [{"id": "summary", "visible": True}]
    [hidden] = json.loads(files["hidden_alternatives.json"])
    assert (hidden["webshop_id"], hidden["alternative_webshop_id"]) == (ids["webshop_id"], 7)
    account = json.loads(files["account.json"])
    assert account["id"] == str(me)
    assert account["ah_account"]["status"] == "ok"
    [receipt] = json.loads(files["receipts.json"])
    assert receipt["total_cents"] == 450
    assert [line["name"] for line in receipt["lines"]] == ["MELK"]
    assert [d["name"] for d in receipt["discounts"]] == ["Bonus melk"]
    [group] = json.loads(files["groups.json"])
    assert group["name"] == "Snacks" and len(group["taxonomy_ids"]) == 1
    [override] = json.loads(files["overrides.json"])
    assert override["hq_id"] == ids["hq_id"]
    assert override["category_group_id"] == str(ids["group"])
    [budget] = json.loads(files["budgets.json"])
    assert budget["scope"] == "me" and budget["amount_cents"] == 40000
    [member_of] = json.loads(files["households.json"])
    assert member_of["id"] == str(household) and member_of["role"] == "owner"
    notifications = json.loads(files["notifications.json"])
    assert [target["kind"] for target in notifications["targets"]] == ["ntfy"]
    csv_text = files["lines.csv"].decode("utf-8-sig")
    assert csv_text.splitlines()[0].startswith("date,receipt_id")
    assert "MELK" in csv_text


async def test_export_holds_no_secrets(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    await _seed(owner, await _user_id(api_client))
    everything = b"".join((await _export(api_client)).values())
    for secret in (b"ACCESS-SECRET", b"REFRESH-SECRET", b"URL-SECRET-ENC"):
        assert secret not in everything


async def test_export_leaves_out_other_peoples_data(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id, ben_id = await _user_id(anna), await _user_id(ben)
    await _household(owner, anna_id, ben_id)
    await _seed(owner, anna_id)
    ben_receipt = await _receipt(owner, ben_id, AT + timedelta(hours=1), total=777)
    ben_hq, _ = await _product(owner, _path(), "Bens product")
    await _line(owner, ben_receipt, ben_id, ben_hq, name="BENS KAAS", amount=777)
    await _group(owner, ben_id, "Bens groep", "#00ff00", [])
    await owner.execute(
        "insert into budget (user_id, category_key, amount_cents) values ($1, null, 12345)", ben_id
    )

    files = await _export(anna)

    text = b"".join(files.values()).decode("utf-8", "replace")
    assert "BENS KAAS" not in text and "Bens groep" not in text and str(ben_id) not in text
    assert "12345" not in files["budgets.json"].decode()
    [receipt] = json.loads(files["receipts.json"])
    assert receipt["total_cents"] == 450
    [household] = json.loads(files["households.json"])
    assert household["member_count"] == 2
    assert "members" not in household


async def test_export_includes_the_budgets_of_the_users_households(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    household = await _household(owner, await _user_id(anna), await _user_id(ben))
    await owner.execute(
        "insert into budget (household_id, category_key, amount_cents) values ($1, null, 9000)",
        household,
    )
    [budget] = json.loads((await _export(ben))["budgets.json"])
    assert budget["scope"] == f"household:{household}" and budget["amount_cents"] == 9000


async def test_export_streams_many_receipts_in_batches(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(account_export, "BATCH", 3)
    me = await _user_id(api_client)
    hq_id, _ = await _product(owner, _path())
    for index in range(8):
        receipt = await _receipt(owner, me, AT + timedelta(days=index), total=100 + index)
        await _line(owner, receipt, me, hq_id, name=f"ITEM {index}")
    files = await _export(api_client)
    receipts = json.loads(files["receipts.json"])
    assert [r["total_cents"] for r in receipts] == [100 + index for index in range(8)]
    assert all(len(r["lines"]) == 1 for r in receipts)
    assert files["lines.csv"].decode("utf-8-sig").count("ITEM") == 8


async def test_export_has_the_users_personal_prices_without_raw(
    make_api_client: ClientFactory, owner: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(account_export, "BATCH", 2)
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id, ben_id = await _user_id(anna), await _user_id(ben)
    _, webshop_id = await _product(owner, _path())
    for index in range(5):
        await owner.execute(
            "insert into personal_price (user_id, webshop_id, observed_at, now_cents, raw)"
            ' values ($1, $2, $3, $4, \'{"secret": "RAW-ANNA"}\')',
            anna_id,
            webshop_id,
            AT + timedelta(days=index),
            100 + index,
        )
    await owner.execute(
        "insert into personal_price (user_id, webshop_id, observed_at, now_cents)"
        " values ($1, $2, $3, 999)",
        ben_id,
        webshop_id,
        AT,
    )
    files = await _export(anna)
    prices = json.loads(files["personal_prices.json"])
    assert [p["now_cents"] for p in prices] == [100, 101, 102, 103, 104]
    assert all(p["webshop_id"] == webshop_id for p in prices)
    assert "RAW-ANNA" not in files["personal_prices.json"].decode()


async def test_export_of_an_empty_account(api_client: httpx.AsyncClient) -> None:
    files = await _export(api_client)
    assert json.loads(files["receipts.json"]) == []
    assert files["lines.csv"].decode("utf-8-sig").startswith("date,receipt_id")


async def test_export_needs_login(api_client: httpx.AsyncClient) -> None:
    api_client.cookies.clear()
    assert (await api_client.get("/api/account/export")).status_code == 401


async def _count(owner: asyncpg.Connection, table: str, column: str, user: UUID) -> int:
    count = await owner.fetchval(f"select count(*) from {table} where {column} = $1", user)
    assert count is not None
    return count


USER_TABLES = [
    ("web_session", "user_id"),
    ("ah_account", "user_id"),
    ("receipt", "user_id"),
    ("receipt_line", "user_id"),
    ("receipt_discount", "user_id"),
    ("category_group", "user_id"),
    ("category_group_member", "user_id"),
    ("line_override", "user_id"),
    ("budget", "user_id"),
    ("notification_setting", "user_id"),
    ("notification_target", "user_id"),
    ("sync_job", "user_id"),
    ("app_user", "id"),
]


async def _confirm_text(client: httpx.AsyncClient) -> str:
    me = (await client.get("/api/me")).json()
    return me["email"] or me["display_name"]


def _delete(client: httpx.AsyncClient, confirm: str | None) -> Any:
    return client.request("DELETE", "/api/account", json={"confirm": confirm})


async def test_delete_removes_everything_of_the_user_and_nothing_else(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id, ben_id = await _user_id(anna), await _user_id(ben)
    ids = await _seed(owner, anna_id)
    await _seed(owner, ben_id)
    for table, column in USER_TABLES:
        assert await _count(owner, table, column, anna_id) >= 1, table

    response = await _delete(anna, await _confirm_text(anna))

    assert response.status_code == 204
    for table, column in USER_TABLES:
        assert await _count(owner, table, column, anna_id) == 0, table
        assert await _count(owner, table, column, ben_id) >= 1, table
    assert "bonnetje_session" in response.headers["set-cookie"]
    # The shared catalogue stays.
    assert await owner.fetchval(
        "select count(*) from product where webshop_id = $1", ids["webshop_id"]
    )
    assert (await anna.get("/api/me")).status_code == 401


async def test_delete_needs_the_users_name_typed(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    for wrong in ("someone else", "", None):
        response = await _delete(api_client, wrong)
        assert response.status_code in (400, 422)
    assert await _count(owner, "app_user", "id", me) == 1


async def test_delete_accepts_the_email_when_there_is_one(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    await owner.execute("update app_user set email = 'Dev@Example.com' where id = $1", me)
    assert (await _delete(api_client, "Dev User")).status_code == 422
    assert (await _delete(api_client, " dev@example.com ")).status_code == 204
    assert await _count(owner, "app_user", "id", me) == 0


async def test_delete_needs_the_csrf_header(
    api_client: httpx.AsyncClient, owner: asyncpg.Connection
) -> None:
    me = await _user_id(api_client)
    confirm = await _confirm_text(api_client)
    response = await api_client.request(
        "DELETE", "/api/account", json={"confirm": confirm}, headers={"X-Requested-With": ""}
    )
    assert response.status_code == 403
    assert await _count(owner, "app_user", "id", me) == 1


async def test_delete_needs_login(api_client: httpx.AsyncClient) -> None:
    api_client.cookies.clear()
    assert (await _delete(api_client, "x")).status_code == 401


async def _roles(owner: asyncpg.Connection, household: UUID) -> dict[UUID, str]:
    rows = await owner.fetch(
        "select user_id, role from household_member where household_id = $1", household
    )
    return {row["user_id"]: row["role"] for row in rows}


async def test_deleting_the_last_owner_hands_the_household_to_the_longest_member(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben, cleo = [await make_api_client(n) for n in ("Anna", "Ben", "Cleo")]
    anna_id, ben_id, cleo_id = await _user_id(anna), await _user_id(ben), await _user_id(cleo)
    household = await _household(owner, anna_id, ben_id, cleo_id)
    await owner.execute(
        "update household_member set joined_at = now() - interval '1 day'"
        " where household_id = $1 and user_id = $2",
        household,
        cleo_id,
    )
    await owner.execute(
        "insert into budget (household_id, category_key, amount_cents) values ($1, null, 9000)",
        household,
    )
    await owner.execute(
        "insert into household_invite (token_hash, household_id, created_by, expires_at)"
        " values ('tok-anna', $1, $2, now() + interval '1 day')",
        household,
        anna_id,
    )

    assert (await _delete(anna, await _confirm_text(anna))).status_code == 204

    assert await _roles(owner, household) == {cleo_id: "owner", ben_id: "member"}
    assert (
        await owner.fetchval("select created_by from household where id = $1", household) == cleo_id
    )
    assert (
        await owner.fetchval("select count(*) from budget where household_id = $1", household) == 1
    )
    assert (
        await owner.fetchval("select count(*) from household_invite where token_hash = 'tok-anna'")
        == 0
    )


async def test_deleting_a_sole_member_deletes_the_household(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna = await make_api_client("Anna")
    household = await _household(owner, await _user_id(anna))
    await owner.execute(
        "insert into budget (household_id, category_key, amount_cents) values ($1, null, 9000)",
        household,
    )
    assert (await _delete(anna, await _confirm_text(anna))).status_code == 204
    assert await owner.fetchval("select count(*) from household where id = $1", household) == 0
    assert (
        await owner.fetchval("select count(*) from budget where household_id = $1", household) == 0
    )


async def test_deleting_one_of_two_owners_keeps_the_household_as_it_is(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id, ben_id = await _user_id(anna), await _user_id(ben)
    household = await _household(owner, anna_id, ben_id)
    await owner.execute(
        "update household_member set role = 'owner' where household_id = $1 and user_id = $2",
        household,
        ben_id,
    )
    assert (await _delete(anna, await _confirm_text(anna))).status_code == 204
    assert await _roles(owner, household) == {ben_id: "owner"}
    assert (
        await owner.fetchval("select created_by from household where id = $1", household) == ben_id
    )


async def test_deleting_a_member_leaves_the_household_to_the_others(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id, ben_id = await _user_id(anna), await _user_id(ben)
    household = await _household(owner, anna_id, ben_id)
    await owner.execute(
        "insert into household_invite (token_hash, household_id, created_by, expires_at, used_by)"
        " values ('tok-used', $1, $2, now() + interval '1 day', $3)",
        household,
        anna_id,
        ben_id,
    )
    assert (await _delete(ben, await _confirm_text(ben))).status_code == 204
    assert await _roles(owner, household) == {anna_id: "owner"}
    used_by = await owner.fetchval(
        "select used_by from household_invite where token_hash = 'tok-used'"
    )
    assert used_by is None


async def test_a_creator_who_left_the_household_can_delete_their_account(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id, ben_id = await _user_id(anna), await _user_id(ben)
    household = await _household(owner, anna_id, ben_id)
    await owner.execute(
        "update household_member set role = 'owner' where household_id = $1 and user_id = $2",
        household,
        ben_id,
    )
    await owner.execute(
        "delete from household_member where household_id = $1 and user_id = $2",
        household,
        anna_id,
    )
    assert await owner.fetchval("select created_by from household where id = $1", household) == (
        anna_id
    )
    assert (await _delete(anna, await _confirm_text(anna))).status_code == 204
    assert await _count(owner, "app_user", "id", anna_id) == 0
    assert await owner.fetchval("select created_by from household where id = $1", household) == (
        ben_id
    )
    assert await _roles(owner, household) == {ben_id: "owner"}


async def test_the_delete_function_checks_the_last_admin_itself(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, _ = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id = await _user_id(anna)
    await owner.execute("update app_user set is_admin = (id = $1)", anna_id)
    with pytest.raises(DBAPIError, match="last_admin"):
        async with user_session(anna_id) as session:
            await session.execute(text("select bonnetje_delete_account()"))
    assert await _count(owner, "app_user", "id", anna_id) == 1


async def test_two_admins_deleting_at_once_leave_one_admin(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id, ben_id = await _user_id(anna), await _user_id(ben)
    await make_api_client("Cleo")
    await owner.execute("update app_user set is_admin = (id in ($1, $2))", anna_id, ben_id)
    confirm_anna, confirm_ben = await _confirm_text(anna), await _confirm_text(ben)
    responses = await asyncio.gather(_delete(anna, confirm_anna), _delete(ben, confirm_ben))
    assert sorted(r.status_code for r in responses) == [204, 409]
    admins = await owner.fetchval(
        "select count(*) from app_user where is_admin and disabled_at is null"
    )
    assert admins == 1


async def _only_user(owner: asyncpg.Connection, keep: UUID) -> None:
    """Leave one user in the database, so the sole-user case can be tested."""
    await owner.execute("delete from household")
    await owner.execute("delete from app_user where id <> $1", keep)


async def test_the_last_admin_cannot_delete_their_account(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id = await _user_id(anna)
    await owner.execute("update app_user set is_admin = (id = $1)", anna_id)
    response = await _delete(anna, await _confirm_text(anna))
    assert response.status_code == 409
    assert response.json()["detail"] == "last_admin"
    assert response.json()["message"] == "Make another user admin first"
    assert await _count(owner, "app_user", "id", anna_id) == 1
    # A disabled second admin does not count.
    await owner.execute(
        "update app_user set is_admin = true, disabled_at = now() where id = $1",
        await _user_id(ben),
    )
    assert (await _delete(anna, await _confirm_text(anna))).status_code == 409


async def test_an_admin_may_delete_their_account_when_another_admin_exists(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    anna_id, ben_id = await _user_id(anna), await _user_id(ben)
    await owner.execute("update app_user set is_admin = (id in ($1, $2))", anna_id, ben_id)
    assert (await _delete(anna, await _confirm_text(anna))).status_code == 204
    assert await _count(owner, "app_user", "id", anna_id) == 0


async def test_a_member_may_delete_while_an_admin_exists(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna, ben = await make_api_client("Anna"), await make_api_client("Ben")
    await owner.execute("update app_user set is_admin = (id = $1)", await _user_id(anna))
    assert (await _delete(ben, await _confirm_text(ben))).status_code == 204


async def test_the_only_user_may_delete_their_account_even_as_admin(
    make_api_client: ClientFactory, owner: asyncpg.Connection
) -> None:
    anna = await make_api_client("Anna")
    anna_id = await _user_id(anna)
    await _only_user(owner, anna_id)
    await owner.execute("update app_user set is_admin = true where id = $1", anna_id)
    assert (await _delete(anna, await _confirm_text(anna))).status_code == 204
    assert await _count(owner, "app_user", "id", anna_id) == 0
