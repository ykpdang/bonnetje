"""Middleware that sets the browser security headers and limits the size of request bodies."""

from collections.abc import Awaitable, Callable, Mapping
from urllib.parse import urlsplit

from fastapi import Request, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from bonnetje.api.errors import ApiError, error_response

MB = 1024 * 1024
DEFAULT_BODY_LIMIT = MB

# Where product pictures from AH come from.
AH_IMAGE_HOST = "https://static.ah.nl"

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        # ECharts draws its tooltips with inline style attributes.
        "style-src 'self' 'unsafe-inline'",
        f"img-src 'self' data: {AH_IMAGE_HOST}",
        "font-src 'self'",
        "connect-src 'self'",
        "manifest-src 'self'",
        "worker-src 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
    ]
)
HSTS = "max-age=31536000"


def security_headers(public_url: str) -> dict[str, str]:
    """Return the security headers every response carries.

    Strict-Transport-Security is only sent when the app is reached over https, so a local
    http setup is never told to insist on https.

    :param public_url: The address the app is reached at.
    :return: The headers by name.
    """
    headers = {
        "Content-Security-Policy": CONTENT_SECURITY_POLICY,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        # Invite and password links carry their token in the path; never send it to other sites.
        "Referrer-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    }
    if urlsplit(public_url).scheme == "https":
        headers["Strict-Transport-Security"] = HSTS
    return headers


def security_headers_middleware(
    public_url: str,
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """Build a middleware that adds the security headers to every response.

    Responses under /api and /auth also get Cache-Control: no-store, so the browser keeps no
    copy of the user's data after logout. A header the route already set is kept.

    :param public_url: The address the app is reached at.
    :return: The middleware, for app.middleware("http").
    """
    headers = security_headers(public_url)

    async def middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in headers.items():
            response.headers.setdefault(name, value)
        path = request.scope["path"]
        if path in ("/api", "/auth") or path.startswith(("/api/", "/auth/")):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    return middleware


def _too_large(limit: int) -> ApiError:
    size = f"{limit // MB} MB" if limit % MB == 0 else f"{limit} bytes"
    return ApiError(413, "payload_too_large", f"The request body is larger than {size}")


class BodyLimitMiddleware:
    """Refuse request bodies over a size limit before any of the body is parsed.

    A declared Content-Length over the limit is answered with 413 payload_too_large at once.
    A body without one (chunked) is counted while the app reads it, and reading stops with
    the same error once it passes the limit.

    :param app: The app to wrap.
    :param default_limit: The most bytes a body may have.
    :param limits: Other limits for some paths, by exact path.
    """

    def __init__(
        self,
        app: ASGIApp,
        default_limit: int = DEFAULT_BODY_LIMIT,
        limits: Mapping[str, int] | None = None,
    ) -> None:
        self.app = app
        self.default_limit = default_limit
        self.limits = dict(limits or {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.limits.get(scope["path"], self.default_limit)
        declared = next(
            (value for name, value in scope["headers"] if name == b"content-length"), None
        )
        if declared is not None and declared.isdigit() and int(declared) > limit:
            error = _too_large(limit)
            await error_response(error.status_code, error.code, error.message)(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # An HTTP error, so FastAPI passes it on to the error handler unchanged.
                    raise _too_large(limit)
            return message

        await self.app(scope, limited_receive, send)
