"""The FastAPI application."""

import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from authlib.integrations.starlette_client import (  # pyrefly: ignore[untyped-import]
    OAuth,
    StarletteOAuth2App,
)
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from bonnetje.api import auth, local_auth
from bonnetje.api.deps import current_user, renewed_cookie_middleware, require_csrf
from bonnetje.api.errors import (
    ApiError,
    error_response,
    http_error_handler,
    internal_error_handler,
    validation_error_handler,
)
from bonnetje.api.middleware import (
    DEFAULT_BODY_LIMIT,
    BodyLimitMiddleware,
    security_headers_middleware,
)
from bonnetje.api.routes import (
    account,
    admin,
    ah_account,
    alternatives,
    anomalies,
    budgets,
    categories,
    data,
    habits,
    households,
    insights,
    me,
    notifications,
    overview,
    products,
    quality,
    stores,
)
from bonnetje.app_settings import SavedSettings
from bonnetje.config import Settings
from bonnetje.db.engine import dispose_engine, process_engine, system_session
from bonnetje.startup import check_startup, load_settings

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})
GZIP_MIN_BYTES = 1000
# Paths the frontend fallback never answers; they keep their own JSON 404s.
RESERVED_PREFIXES = frozenset({"api", "auth", "healthz"})
MANIFEST_TYPE = "application/manifest+json"
# The login cookie only holds OIDC state between /auth/login and /auth/callback.
LOGIN_COOKIE = "bonnetje_login"
LOGIN_COOKIE_SECONDS = 3600
# Bodies may be larger only where the user pastes the AH login page.
BODY_LIMITS = {"/api/ah-account/link": ah_account.MAX_BODY_BYTES}


def _check_settings(settings: Settings) -> None:
    if settings.auth_mode == "dev":
        host = urlsplit(settings.public_url).hostname
        if host not in LOCAL_HOSTS:
            raise RuntimeError(
                f"Dev mode logs anyone in, so it only runs on localhost; the public URL host"
                f" is {host!r}. Set BONNETJE_AUTH_MODE=normal."
            )
    problems = settings.auth_problems()
    if problems:
        raise RuntimeError(" ".join(problems))


def _oidc_client(settings: Settings) -> StarletteOAuth2App:
    oauth = OAuth()
    return oauth.register(
        "oidc",
        client_id=settings.oidc_client_id,
        client_secret=settings.oidc_client_secret,
        server_metadata_url=f"{str(settings.oidc_issuer).rstrip('/')}/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
    )


def _csrf_protected(path: str) -> bool:
    return path in ("/api", "/auth") or path.startswith(("/api/", "/auth/"))


async def _csrf_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    # A middleware, not a route dependency, so it also covers requests that match no
    # route: every non-GET under /api is refused without the header.
    if _csrf_protected(request.scope["path"]):
        try:
            require_csrf(request)
        except ApiError as exc:
            return error_response(exc.status_code, exc.code, exc.message)
    return await call_next(request)


def dev_hosts(settings: Settings) -> frozenset[str]:
    """Return the host names dev mode answers.

    :param settings: The settings, whose dev_allowed_hosts adds names to localhost.
    :return: The lower-cased host names.
    """
    extra = {name.strip().lower() for name in settings.dev_allowed_hosts.split(",")}
    return LOCAL_HOSTS | frozenset(name for name in extra if name)


def _dev_local_only_middleware(
    allowed: frozenset[str],
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    async def middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # Dev mode logs anyone in. The public URL check at startup misses an app that is
        # still reached through a proxy or a published port, so every request must name a
        # local host or one listed in BONNETJE_DEV_ALLOWED_HOSTS.
        host = urlsplit(f"//{request.headers.get('host', '')}").hostname
        if host not in allowed:
            return error_response(403, "dev_mode_local_only", "Dev mode only answers requests to localhost")
        return await call_next(request)

    return middleware


def _static_file(static_dir: Path, path: str) -> Path | None:
    """Find the file under the static directory that a URL path names.

    :param static_dir: The directory the built frontend is served from.
    :param path: The URL path, relative to that directory.
    :return: The resolved file, or None when the path names no file inside the directory.
    """
    root = static_dir.resolve()
    try:
        candidate = (root / path).resolve()
        if candidate.is_file() and candidate.is_relative_to(root):
            return candidate
    except ValueError:
        # Paths with a null byte cannot name a file.
        pass
    return None


def _static_response(file: Path, relative: str) -> FileResponse:
    headers = {}
    if relative.startswith("assets/"):
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        # index.html, the service worker and the manifest must always be revalidated.
        headers["Cache-Control"] = "no-cache"
    media_type = MANIFEST_TYPE if file.suffix == ".webmanifest" else None
    return FileResponse(file, media_type=media_type, headers=headers)


def _add_static_routes(app: FastAPI, static_dir: Path) -> None:
    index = static_dir / "index.html"

    async def serve_static(path: str, request: Request) -> FileResponse:
        first = path.split("/", 1)[0]
        if first in RESERVED_PREFIXES or request.method not in ("GET", "HEAD"):
            raise StarletteHTTPException(404, "Not found")
        file = _static_file(static_dir, path)
        if file is None:
            if first == "assets":
                raise StarletteHTTPException(404, "Not found")
            return _static_response(index, "index.html")
        return _static_response(file, path)

    app.add_api_route(
        "/{path:path}",
        serve_static,
        methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )


@asynccontextmanager
async def _startup_checks(app: FastAPI) -> AsyncGenerator[None]:
    """Run the startup checks against the database before the app serves.

    While no user exists, the setup token is logged.

    :param app: The application whose settings are checked.
    """
    async with process_engine().connect() as conn:
        await check_startup(app.state.settings, conn)
    await auth.log_setup_token(app.state.settings)
    try:
        yield
    finally:
        await dispose_engine()


def create_app(settings: Settings, static_dir: Path | None = None, *, startup_checks: bool = False) -> FastAPI:
    """Build the app: /auth routes, /api routes, sessions, CSRF and error handling.

    Every request under /api and /auth other than GET and HEAD needs the CSRF header. Every
    response carries the security headers (Content-Security-Policy, Referrer-Policy and
    more; Strict-Transport-Security when the public URL is https). Request bodies over 1 MB
    are refused with 413, except on the AH link route, which takes 2 MB. In dev mode, a
    request whose Host is not localhost or 127.0.0.1 is refused with 403. The X-Forwarded-For and
    X-Forwarded-Proto headers are applied only for connections from
    BONNETJE_TRUSTED_PROXIES; run uvicorn with --no-proxy-headers so it does not apply them
    first.

    :param settings: The configuration built from the environment. Routes read the settings
        in force, with the values saved on the Admin page, through request_settings.
    :param static_dir: The built frontend. When set, its files are served, and any GET
        that is not under /api or /auth and names no file returns its index.html.
    :param startup_checks: Check the database role and the migrations when the app starts,
        and while no user exists, make a setup token and log it.
    :return: The app.
    :raises RuntimeError: In dev mode when the public URL host is not localhost or
        127.0.0.1; otherwise when the session secret is a placeholder or not random, when
        only one of the OIDC issuer and client id is set, or when neither OIDC nor local
        accounts are enabled.
    """
    _check_settings(settings)
    app = FastAPI(
        title="Bonnetje",
        openapi_url="/api/openapi.json",
        docs_url=None,
        redoc_url=None,
        lifespan=_startup_checks if startup_checks else None,
    )
    app.state.settings = settings
    app.state.saved_settings = SavedSettings()
    app.state.oidc = _oidc_client(settings) if settings.oidc_enabled else None

    # Innermost, so a body that grows past the limit while the route reads it raises inside
    # the route, where the error handlers turn it into a 413.
    app.add_middleware(BodyLimitMiddleware, default_limit=DEFAULT_BODY_LIMIT, limits=BODY_LIMITS)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie=LOGIN_COOKIE,
        max_age=LOGIN_COOKIE_SECONDS,
        same_site="lax",
        https_only=settings.auth_mode != "dev",
    )
    app.middleware("http")(renewed_cookie_middleware)
    app.middleware("http")(_csrf_middleware)
    if settings.auth_mode == "dev":
        app.middleware("http")(_dev_local_only_middleware(dev_hosts(settings)))
    app.middleware("http")(security_headers_middleware(settings.public_url))
    app.add_middleware(GZipMiddleware, minimum_size=GZIP_MIN_BYTES)
    # Outermost: the client address the login throttle sees comes from X-Forwarded-For only
    # when the connection comes from a trusted proxy.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxies)

    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, internal_error_handler)

    app.include_router(auth.router)
    app.include_router(local_auth.router)
    api = APIRouter(prefix="/api", dependencies=[Depends(current_user)])
    api.include_router(me.router)
    api.include_router(admin.router)
    api.include_router(account.router)
    api.include_router(notifications.router)
    api.include_router(ah_account.router)
    api.include_router(data.router)
    api.include_router(products.router)
    api.include_router(quality.router)
    api.include_router(categories.router)
    api.include_router(households.router)
    api.include_router(anomalies.router)
    api.include_router(budgets.router)
    api.include_router(insights.router)
    api.include_router(alternatives.router)
    api.include_router(overview.router)
    api.include_router(habits.router)
    api.include_router(stores.router)
    app.include_router(api)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, bool]:
        async with system_session() as session:
            await session.execute(text("select 1"))
        return {"ok": True}

    if static_dir is not None:
        _add_static_routes(app, static_dir)
    return app


def app_factory() -> FastAPI:
    """Build the app from the environment, for uvicorn's factory mode.

    Serves the frontend from BONNETJE_STATIC_DIR (default /app/static) when that
    directory exists.

    :return: The app.
    """
    static_dir = Path(os.environ.get("BONNETJE_STATIC_DIR", "/app/static"))
    return create_app(
        load_settings(),
        static_dir=static_dir if static_dir.is_dir() else None,
        startup_checks=True,
    )
