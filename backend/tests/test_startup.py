import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from bonnetje import startup
from bonnetje.api.app import create_app
from bonnetje.config import Settings
from bonnetje.db.engine import make_engine
from bonnetje.startup import StartupError, check_startup, load_settings


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "auth_mode": "dev",
        "oidc_issuer": None,
        "oidc_client_id": None,
    }
    return Settings(**{**base, **overrides})  # pyrefly: ignore[bad-argument-type]


async def _check(url: str, settings: Settings) -> None:
    engine = make_engine(url)
    try:
        async with engine.connect() as conn:
            await check_startup(settings, conn)
    finally:
        await engine.dispose()


async def test_no_login_method_listed(app_url: str) -> None:
    with pytest.raises(StartupError) as raised:
        await _check(app_url, _settings(auth_mode="normal", auth_local=False))
    message = str(raised.value)
    assert "BONNETJE_OIDC_ISSUER" in message
    assert "BONNETJE_OIDC_CLIENT_ID" in message
    assert "BONNETJE_AUTH_LOCAL" in message


async def test_half_configured_oidc_listed(app_url: str) -> None:
    with pytest.raises(StartupError, match="BONNETJE_OIDC_CLIENT_ID is missing"):
        await _check(app_url, _settings(auth_mode="normal", oidc_issuer="https://idp"))


@pytest.mark.parametrize("secret", ["dev-only-session-secret-0123456789abcdef", "s" * 40])
async def test_placeholder_session_secret_refused(app_url: str, secret: str) -> None:
    settings = _settings(auth_mode="normal", session_secret=secret)
    with pytest.raises(StartupError, match="BONNETJE_SESSION_SECRET is a placeholder"):
        await _check(app_url, settings)
    with pytest.raises(RuntimeError, match="BONNETJE_SESSION_SECRET is a placeholder"):
        create_app(settings)
    assert secret not in str(settings.auth_problems())


async def test_placeholder_session_secret_allowed_in_dev_mode(app_url: str) -> None:
    await _check(
        app_url,
        _settings(auth_mode="dev", session_secret="dev-only-session-secret-0123456789abcdef"),
    )


async def test_local_accounts_alone_pass(app_url: str) -> None:
    await _check(app_url, _settings(auth_mode="normal"))


async def test_dev_mode_skips_oidc_check(app_url: str) -> None:
    await _check(app_url, _settings(auth_mode="dev"))


async def test_app_role_passes(app_url: str) -> None:
    await _check(
        app_url,
        _settings(auth_mode="oidc", oidc_issuer="https://idp", oidc_client_id="client"),
    )


async def test_owner_role_rejected(owner_url: str) -> None:
    with pytest.raises(StartupError, match="owns tables"):
        await _check(owner_url, _settings())


async def test_owner_role_also_flagged_for_bypassing_rls(owner_url: str) -> None:
    with pytest.raises(StartupError, match="bypass row-level security"):
        await _check(owner_url, _settings())


async def test_all_problems_in_one_message(owner_url: str) -> None:
    with pytest.raises(StartupError) as raised:
        await _check(owner_url, _settings(auth_mode="oidc", auth_local=False))
    message = str(raised.value)
    assert "BONNETJE_OIDC_ISSUER" in message
    assert "owns tables" in message


async def test_migrations_behind_head_rejected(
    app_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(startup, "_head_revision", lambda: "9999_future")
    with pytest.raises(StartupError, match="not at head"):
        await _check(app_url, _settings())


async def test_unmigrated_database_rejected(app_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_table(_: AsyncConnection) -> str | None:
        return None

    monkeypatch.setattr(startup, "_current_revision", no_table)
    with pytest.raises(StartupError, match="not at head"):
        await _check(app_url, _settings())


def test_load_settings_names_variables_not_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_SESSION_SECRET", "too-short-secret-value")
    monkeypatch.delenv("BONNETJE_TOKEN_ENCRYPTION_KEY")
    with pytest.raises(StartupError) as raised:
        load_settings()
    message = str(raised.value)
    assert "BONNETJE_SESSION_SECRET" in message
    assert "BONNETJE_TOKEN_ENCRYPTION_KEY" in message
    assert "too-short-secret-value" not in message
    assert not isinstance(raised.value, ValidationError)


def test_load_settings_names_invalid_encryption_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_TOKEN_ENCRYPTION_KEY", "not-a-fernet-key-value")
    with pytest.raises(StartupError) as raised:
        load_settings()
    message = str(raised.value)
    assert "BONNETJE_TOKEN_ENCRYPTION_KEY" in message
    assert "not-a-fernet-key-value" not in message


def test_the_cli_names_the_bad_variable_and_exits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from bonnetje import cli

    monkeypatch.setenv("BONNETJE_SESSION_SECRET", "too-short-secret-value")
    assert cli.main(["setup-token"]) == 1
    error = capsys.readouterr().err
    assert "BONNETJE_SESSION_SECRET" in error
    assert "too-short-secret-value" not in error
