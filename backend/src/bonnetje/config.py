"""Application settings, read from BONNETJE_* environment variables."""

from functools import lru_cache
from ipaddress import ip_network
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cryptography.fernet import Fernet
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The ranges of the integer settings that can also be saved on the Admin page.
SyncHour = Annotated[int, Field(ge=0, le=23)]
SessionDays = Annotated[int, Field(ge=1, le=365)]
MaxTargets = Annotated[int, Field(ge=0)]
IntervalDays = Annotated[int, Field(ge=1)]
CatalogueRequests = Annotated[int, Field(ge=1, le=1000)]
SimilarRequests = Annotated[int, Field(ge=1, le=500)]
AssortmentRequests = Annotated[int, Field(ge=0, le=2000)]

# The session secret signs the OIDC login cookie, so it must be hard to guess.
MIN_SESSION_SECRET_CHARS = 32
# Secrets published in the repository's examples. Normal mode refuses them.
PLACEHOLDER_SESSION_SECRETS = frozenset({"dev-only-session-secret-0123456789abcdef"})
# A random secret of 32 or more characters has far more different characters than this.
MIN_SESSION_SECRET_DISTINCT_CHARS = 8
MIN_SETUP_TOKEN_CHARS = 24

_PLAIN_SCHEMES = ("postgresql", "postgres")
_ASYNCPG_SCHEME = "postgresql+asyncpg"


def to_asyncpg_url(url: str) -> str:
    """Rewrite a plain PostgreSQL URL into the form SQLAlchemy needs for asyncpg.

    Only the scheme and the query string change. The user, password, host and
    database are kept byte for byte, so URL-encoded passwords survive. The libpq
    parameter sslmode becomes ssl, which asyncpg accepts with the same values,
    unless ssl is already set.

    :param url: A postgresql, postgres or postgresql+asyncpg URL.
    :return: The URL with the postgresql+asyncpg scheme.
    """
    parts = urlsplit(url)
    scheme = _ASYNCPG_SCHEME if parts.scheme in _PLAIN_SCHEMES else parts.scheme
    params = parse_qsl(parts.query, keep_blank_values=True)
    names = {name for name, _ in params}
    translated = [
        ("ssl" if name == "sslmode" else name, value)
        for name, value in params
        if not (name == "sslmode" and "ssl" in names)
    ]
    query = urlencode(translated) if "sslmode" in names else parts.query
    return urlunsplit(parts._replace(scheme=scheme, query=query))


class Settings(BaseSettings):
    """All runtime configuration. Every field maps to BONNETJE_<FIELD>."""

    model_config = SettingsConfigDict(env_prefix="BONNETJE_", env_file=".env", extra="ignore")

    database_url: str
    database_migration_url: str | None = None
    db_app_role: str = "bonnetje_app"

    @field_validator("database_url", "database_migration_url")
    @classmethod
    def _asyncpg_scheme(cls, value: str | None) -> str | None:
        """Accept the plain URLs that CloudNativePG writes.

        :return: The URL in asyncpg form, or None if unset.
        """
        return None if value is None else to_asyncpg_url(value)

    public_url: str = "http://localhost:8000"
    # Comma-separated IP addresses and networks of the reverse proxies whose
    # X-Forwarded-For and X-Forwarded-Proto headers are believed.
    trusted_proxies: str = "127.0.0.1"

    @field_validator("trusted_proxies")
    @classmethod
    def _proxy_networks(cls, value: str) -> str:
        """Accept only IP addresses and networks, so no client can be trusted by accident.

        :return: The value, unchanged.
        :raises ValueError: When an entry is empty, a host name, "*" or not a valid network.
        """
        for entry in value.split(","):
            try:
                ip_network(entry.strip(), strict=False)
            except ValueError:
                raise ValueError(
                    "must be comma-separated IP addresses or networks, such as 10.0.0.0/8"
                ) from None
        return value

    # "normal" offers local accounts and OIDC as configured below; "dev" logs anyone in and
    # offers nothing else. "oidc" is read as "normal".
    auth_mode: Literal["normal", "dev"] = "normal"
    # Extra host names (comma-separated) that dev mode answers besides localhost, for a test
    # instance on a trusted private network such as a VPN. Dev mode logs anyone in, so
    # everyone who can reach one of these names gets in.
    dev_allowed_hosts: str = ""
    auth_local: bool = True
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    # Shown on the login button. When unset, the first label of the issuer's host.
    oidc_provider_name: str | None = None
    session_secret: str = Field(min_length=MIN_SESSION_SECRET_CHARS)
    session_days: SessionDays = 30
    # Creates the first admin. When unset, the api makes a random token while no user exists
    # and prints it in its log once.
    setup_token: str | None = None

    @field_validator("setup_token")
    @classmethod
    def _setup_token_length(cls, value: str | None) -> str | None:
        """Treat a blank setup token as unset, and refuse one that is easy to guess.

        :return: The token, or None when it is blank.
        :raises ValueError: When it is shorter than MIN_SETUP_TOKEN_CHARS. The message does
            not repeat the value.
        """
        if value is None or not value.strip():
            return None
        if len(value) < MIN_SETUP_TOKEN_CHARS:
            raise ValueError(f"must be at least {MIN_SETUP_TOKEN_CHARS} characters")
        return value

    @field_validator("auth_mode", mode="before")
    @classmethod
    def _oidc_means_normal(cls, value: object) -> object:
        """Read the auth mode "oidc" as "normal".

        :return: The mode.
        """
        return "normal" if value == "oidc" else value

    @property
    def oidc_enabled(self) -> bool:
        """Whether users can log in through OIDC: not in dev mode, and issuer and client set."""
        return self.auth_mode == "normal" and bool(self.oidc_issuer and self.oidc_client_id)

    @property
    def oidc_display_name(self) -> str | None:
        """The provider's name for the login button, or None when OIDC is off.

        It is the configured name, or else the first label of the issuer's host
        (authentik.example.com gives authentik).
        """
        if not self.oidc_enabled:
            return None
        if self.oidc_provider_name and self.oidc_provider_name.strip():
            return self.oidc_provider_name.strip()
        host = urlsplit(str(self.oidc_issuer)).hostname or ""
        return host.split(".")[0] or None

    @property
    def local_enabled(self) -> bool:
        """Whether users can log in with a username and password: not in dev mode."""
        return self.auth_mode == "normal" and self.auth_local

    def auth_problems(self) -> list[str]:
        """List what is wrong with the login settings outside dev mode.

        :return: One message per problem; empty when the settings are usable.
        """
        if self.auth_mode == "dev":
            return []
        problems = []
        if (
            self.session_secret in PLACEHOLDER_SESSION_SECRETS
            or len(set(self.session_secret)) < MIN_SESSION_SECRET_DISTINCT_CHARS
        ):
            problems.append(
                "BONNETJE_SESSION_SECRET is a placeholder or not random. Make a new one, for"
                ' example with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        if bool(self.oidc_issuer) != bool(self.oidc_client_id):
            missing = "BONNETJE_OIDC_CLIENT_ID" if self.oidc_issuer else "BONNETJE_OIDC_ISSUER"
            problems.append(
                f"OIDC login needs BONNETJE_OIDC_ISSUER and BONNETJE_OIDC_CLIENT_ID; {missing}"
                " is missing."
            )
        elif not self.oidc_enabled and not self.auth_local:
            problems.append(
                "No login method is enabled. Set BONNETJE_OIDC_ISSUER and"
                " BONNETJE_OIDC_CLIENT_ID, or set BONNETJE_AUTH_LOCAL=true."
            )
        return problems

    token_encryption_key: str
    sync_hour: SyncHour = 6

    @field_validator("token_encryption_key")
    @classmethod
    def _fernet_key(cls, value: str) -> str:
        """Refuse a key that Fernet cannot use, before any AH code is spent on it.

        :return: The key, unchanged.
        :raises ValueError: When the value is not a url-safe base64 key of 32 bytes. The
            message does not repeat the value.
        """
        try:
            Fernet(value.encode())
        except ValueError:
            raise ValueError(
                "must be a Fernet key (32 bytes, url-safe base64, 44 characters)"
            ) from None
        return value

    # Instance-wide switch for notifications. When false the worker sends nothing, and the API
    # reports notifications as off.
    notifications_enabled: bool = True
    # Let every user send notifications to private and internal addresses, such as a
    # self-hosted ntfy on the local network. Otherwise only admins may.
    notifications_allow_private: bool = False
    # How many notification URLs a user may have; 0 means no limit. Admins have no limit.
    notifications_max_targets: MaxTargets = 10

    ah_api_base: str = "https://api.ah.nl"
    ah_login_base: str = "https://login.ah.nl"
    # When set, every account sends this user agent instead of its own device profile.
    ah_user_agent: str | None = None
    # The Albert Heijn app version sent by accounts linked as an iPhone and as an Android
    # phone, in the user agent and the x-client-version header.
    ah_client_version: str = "9.28"
    ah_android_client_version: str = "9.49.0"
    ah_requests_per_second: float = 2.0
    # How much the gap between requests varies around its mean, from 0 (even spacing) to below
    # 1. At 0.5 each gap lies between 0.5 and 1.8 times the mean gap; the average rate stays
    # ah_requests_per_second.
    ah_request_jitter: float = Field(0.5, ge=0, lt=1)
    # Pause briefly now and then during long runs, as a person would.
    ah_request_pauses: bool = True
    # Crawl AH's whole range into the shared catalogue, a new crawl at most every
    # catalogue_interval_days, with an anonymous AH session of its own. The worker runs one slice a
    # day of at most catalogue_requests_per_day requests, which normally holds a whole crawl.
    catalogue_enabled: bool = True
    catalogue_interval_days: IntervalDays = 7
    catalogue_requests_per_day: CatalogueRequests = 400
    # The most requests a day the worker spends on AH's similar products, counted since it
    # started.
    similar_requests_per_day: SimilarRequests = 30
    # The most requests a day the worker spends checking which products the stores users chose
    # carry, counted since it started. 0 turns "my store" off; it is also off while the
    # catalogue is.
    assortment_requests_per_day: AssortmentRequests = 300

    @property
    def stores_enabled(self) -> bool:
        """Whether users can choose their store: the catalogue is on and checks are allowed."""
        return self.catalogue_enabled and self.assortment_requests_per_day > 0

    @field_validator("ah_user_agent")
    @classmethod
    def _blank_user_agent(cls, value: str | None) -> str | None:
        """Treat an empty override, as written by an unset compose variable, as no override.

        :return: The override, or None when it is blank.
        """
        return value.strip() or None if value else None


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, built once from the environment.

    :return: The cached settings instance.
    """
    return Settings()  # pyrefly: ignore[missing-argument]
