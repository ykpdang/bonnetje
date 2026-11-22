import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from bonnetje.config import Settings

FERNET_KEY = Fernet.generate_key().decode()


def test_trusted_proxies_default_to_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _settings(monkeypatch, "postgresql://x:y@db/ah").trusted_proxies == "127.0.0.1"


@pytest.mark.parametrize("value", ["10.0.0.0/8", "172.16.0.1, 172.17.0.0/16", "::1, fd00::/8"])
def test_trusted_proxies_accept_addresses_and_networks(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("BONNETJE_TRUSTED_PROXIES", value)
    assert _settings(monkeypatch, "postgresql://x:y@db/ah").trusted_proxies == value


@pytest.mark.parametrize("value", ["*", "proxy.example", "10.0.0.0/33", ""])
def test_trusted_proxies_refuse_anything_else(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("BONNETJE_TRUSTED_PROXIES", value)
    with pytest.raises(ValidationError, match="trusted_proxies"):
        _settings(monkeypatch, "postgresql://x:y@db/ah")


def _settings(
    monkeypatch: pytest.MonkeyPatch, url: str, migration_url: str | None = None
) -> Settings:
    monkeypatch.setenv("BONNETJE_DATABASE_URL", url)
    if migration_url is not None:
        monkeypatch.setenv("BONNETJE_DATABASE_MIGRATION_URL", migration_url)
    monkeypatch.setenv("BONNETJE_SESSION_SECRET", "s" * 32)
    monkeypatch.setenv("BONNETJE_TOKEN_ENCRYPTION_KEY", FERNET_KEY)
    return Settings()


@pytest.mark.parametrize("scheme", ["postgresql", "postgres"])
def test_plain_postgres_url_becomes_asyncpg(monkeypatch: pytest.MonkeyPatch, scheme: str) -> None:
    settings = _settings(
        monkeypatch,
        f"{scheme}://app:pw@bonnetje-db-rw:5432/bonnetje",
        f"{scheme}://owner:pw2@bonnetje-db-rw:5432/bonnetje",
    )
    assert settings.database_url == "postgresql+asyncpg://app:pw@bonnetje-db-rw:5432/bonnetje"
    assert (
        settings.database_migration_url
        == "postgresql+asyncpg://owner:pw2@bonnetje-db-rw:5432/bonnetje"
    )


def test_missing_migration_url_stays_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _settings(monkeypatch, "postgresql://a:b@db/ah").database_migration_url is None


def test_asyncpg_url_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "postgresql+asyncpg://a:b@db/ah?ssl=require"
    assert _settings(monkeypatch, url).database_url == url


def test_encoded_password_survives(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, "postgresql://app:p%40ss%2Fw%3Ard@db:5432/ah")
    assert settings.database_url == "postgresql+asyncpg://app:p%40ss%2Fw%3Ard@db:5432/ah"


@pytest.mark.parametrize("mode", ["disable", "require", "verify-full"])
def test_sslmode_becomes_ssl(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    settings = _settings(monkeypatch, f"postgresql://a:b@db/ah?sslmode={mode}")
    assert settings.database_url == f"postgresql+asyncpg://a:b@db/ah?ssl={mode}"


def test_sslmode_translation_keeps_other_params(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, "postgresql://a:b@db/ah?application_name=x&sslmode=require")
    assert settings.database_url == "postgresql+asyncpg://a:b@db/ah?application_name=x&ssl=require"


def test_explicit_ssl_wins_over_sslmode(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, "postgresql://a:b@db/ah?ssl=prefer&sslmode=require")
    assert settings.database_url == "postgresql+asyncpg://a:b@db/ah?ssl=prefer"


def test_short_session_secret_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_SESSION_SECRET", "s" * 31)
    with pytest.raises(ValidationError, match="session_secret"):
        Settings()


def test_short_setup_token_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_SETUP_TOKEN", "admin")
    with pytest.raises(ValidationError, match="at least 24 characters"):
        _settings(monkeypatch, "postgresql://a:b@db/ah")


@pytest.mark.parametrize(("value", "expected"), [("", None), ("x" * 24, "x" * 24)])
def test_setup_token_blank_or_long_enough(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: str | None
) -> None:
    monkeypatch.setenv("BONNETJE_SETUP_TOKEN", value)
    assert _settings(monkeypatch, "postgresql://a:b@db/ah").setup_token == expected


@pytest.mark.parametrize("key", ["k", "<a key made with openssl>", "a" * 44])
def test_invalid_encryption_key_is_refused(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    monkeypatch.setenv("BONNETJE_DATABASE_URL", "postgresql://a:b@db/ah")
    monkeypatch.setenv("BONNETJE_SESSION_SECRET", "s" * 32)
    monkeypatch.setenv("BONNETJE_TOKEN_ENCRYPTION_KEY", key)
    with pytest.raises(ValidationError, match="Fernet key"):
        Settings()


def test_valid_encryption_key_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _settings(monkeypatch, "postgresql://a:b@db/ah").token_encryption_key == FERNET_KEY


@pytest.mark.parametrize(
    ("name", "value"),
    [("SYNC_HOUR", "24"), ("SYNC_HOUR", "-1"), ("SESSION_DAYS", "0"), ("SESSION_DAYS", "366")],
)
def test_hour_and_session_days_are_range_checked(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(f"BONNETJE_{name}", value)
    with pytest.raises(ValidationError):
        Settings()
