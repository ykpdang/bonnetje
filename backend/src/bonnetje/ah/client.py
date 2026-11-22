"""Rate-limited async client for the unofficial AH mobile API.

Error messages never contain tokens, request headers or response bodies. An error does carry
AH's own error code and message, when AH sent them, with anything that looks like a token
removed.
"""

import asyncio
import hashlib
import json as jsonlib
import random
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx

from bonnetje.ah.device import DeviceProfile, pick_device_profile
from bonnetje.config import Settings

MAX_ATTEMPTS = 4
BACKOFF_SECONDS = (1.0, 2.0, 4.0)
MAX_JITTER_SECONDS = 0.5
REQUEST_TIMEOUT_SECONDS = 30.0
# The code exchange runs inside a web request, so it gives up well within a minute.
EXCHANGE_ATTEMPTS = 2
EXCHANGE_TIMEOUT_SECONDS = 10.0

# Gap bounds of the request spacing, as multiples of the mean gap, for a jitter of 1 (the
# bounds are 1 - JITTER_LOW_SPREAD * jitter and 1 + JITTER_HIGH_SPREAD * jitter). The gap
# follows a triangular distribution whose mode is chosen so that its mean is exactly 1.
JITTER_LOW_SPREAD = 1.0
JITTER_HIGH_SPREAD = 1.6
# A pause comes after a random number of requests in a continuous run, and lasts a random
# number of mean gaps. Time spent pausing is paid back by shortening the following gaps, down
# to their lower bound, so the average request rate stays the configured one.
PAUSE_AFTER_REQUESTS = (20, 50)
PAUSE_GAPS = (3.0, 8.0)
# A run ends when the limiter has been idle for this many seconds.
RUN_IDLE_SECONDS = 10.0

RequestKind = Literal["graphql", "token", "rest"]

Params = Sequence[tuple[str, str]] | Mapping[str, str] | None

# AH's error codes for a refresh token it no longer accepts, in lower case. AH answers such a
# refresh with HTTP 401 and reason INVALID_TOKEN; invalid_grant is the OAuth name for it.
REJECTED_TOKEN_CODES = frozenset({"invalid_token", "invalid_grant", "token_revoked"})
MAX_DETAIL_CHARS = 200
MIN_SECRET_CHARS = 8
# Any run of token characters this long is treated as a token and left out of error details.
_TOKEN_LIKE = re.compile(r"[A-Za-z0-9._~+/=-]{20,}")


class AHError(Exception):
    """Any failure talking to the AH API.

    The attributes describe the failure for diagnostics and never hold a token. status is the
    HTTP status of AH's last answer, code and detail are AH's error code and error message
    from that answer, and earlier is the problem of an earlier attempt of the same request
    (such as timeout) when it was retried. Each is None when unknown.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        detail: str | None = None,
        earlier: str | None = None,
    ) -> None:
        """Create an error.

        :param message: The error text, without tokens.
        :param status: The HTTP status of AH's answer.
        :param code: AH's error code, without tokens.
        :param detail: AH's error message or the network problem, without tokens.
        :param earlier: The problem of an earlier attempt of the same request.
        """
        super().__init__(message)
        self.status = status
        self.code = code
        self.detail = detail
        self.earlier = earlier


class AHAuthError(AHError):
    """The AH token is missing, invalid or expired."""


class AHGraphQLError(AHError):
    """The GraphQL response contained errors."""


class AHUnavailable(AHError):
    """AH did not answer usefully after every attempt: timeouts, network errors, 429 or 5xx."""


@dataclass(frozen=True)
class TokenSet:
    """Tokens returned by the AH auth endpoints. The tokens are left out of the repr."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime
    member_id: str | None


class RateLimiter:
    """Spaces out requests so about requests_per_second start each second, on average.

    The gap between requests varies randomly, within bounds, around the mean gap. After a
    random number of requests in a continuous run it also pauses briefly, then catches up so
    the long-run rate stays requests_per_second.
    """

    def __init__(
        self,
        requests_per_second: float,
        jitter: float = 0.5,
        pauses: bool = True,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create a limiter.

        :param requests_per_second: The average request rate.
        :param jitter: How much the gap varies, from 0 (always the mean gap) to below 1. At
            0.5 each gap lies between 0.5 and 1.8 times the mean gap.
        :param pauses: Whether to pause now and then during a long run.
        :param rng: Source of randomness; defaults to a fresh generator.
        :param clock: Returns the current time in seconds.
        :raises ValueError: If the rate is not positive or the jitter is outside [0, 1).
        """
        if requests_per_second <= 0:
            raise ValueError("requests_per_second must be positive")
        if not 0 <= jitter < 1:
            raise ValueError("jitter must be at least 0 and below 1")
        self._interval = 1.0 / requests_per_second
        self._low = 1.0 - JITTER_LOW_SPREAD * jitter
        self._high = 1.0 + JITTER_HIGH_SPREAD * jitter
        self._pauses = pauses
        self._rng = rng or random.Random()
        self._clock = clock
        self._lock = asyncio.Lock()
        self._next_slot = 0.0
        self._run_length = 0
        self._pause_at = self._rng.randint(*PAUSE_AFTER_REQUESTS)
        self._owed = 0.0

    def _gap(self) -> float:
        """Draw the next gap in seconds, paying back owed pause time where the bounds allow."""
        if self._high == self._low:
            factor = 1.0
        else:
            mode = 3.0 - self._low - self._high
            factor = self._rng.triangular(self._low, self._high, mode)
        repay = min(self._owed, (factor - self._low) * self._interval)
        self._owed -= repay
        return factor * self._interval - repay

    async def acquire(self) -> None:
        """Wait until the caller may send a request."""
        async with self._lock:
            now = self._clock()
            if now - self._next_slot > RUN_IDLE_SECONDS:
                self._run_length = 0
                self._owed = 0.0
            gap = self._gap()
            if self._pauses:
                self._run_length += 1
                if self._run_length >= self._pause_at:
                    pause = self._rng.uniform(*PAUSE_GAPS) * self._interval
                    gap += pause
                    self._owed += pause
                    self._run_length = 0
                    self._pause_at = self._rng.randint(*PAUSE_AFTER_REQUESTS)
            slot = max(now, self._next_slot)
            self._next_slot = slot + gap
            if slot > now:
                await asyncio.sleep(slot - now)


_shared_limiters: dict[tuple[float, float, bool], RateLimiter] = {}


def shared_limiter(
    requests_per_second: float, jitter: float = 0.5, pauses: bool = True
) -> RateLimiter:
    """Return the process-wide limiter for a rate, creating it on first use.

    :param requests_per_second: The allowed request rate.
    :param jitter: The gap variation, see RateLimiter.
    :param pauses: Whether the limiter pauses now and then.
    :return: A limiter shared by every client using the same settings.
    """
    key = (requests_per_second, jitter, pauses)
    limiter = _shared_limiters.get(key)
    if limiter is None:
        limiter = _shared_limiters[key] = RateLimiter(requests_per_second, jitter, pauses)
    return limiter


class AHClient:
    """Talks to the AH API with the headers the mobile app sends.

    reauthorize, when set, is awaited the first time AH rejects the access token of a
    GraphQL or REST request; it must give the client a new access token. The request is then
    sent once more. A client calls it at most once in its lifetime, so a token AH keeps
    rejecting ends in AHAuthError instead of a refresh per request.
    """

    def __init__(
        self,
        settings: Settings,
        access_token: str | None = None,
        http: httpx.AsyncClient | None = None,
        limiter: RateLimiter | None = None,
        device: DeviceProfile | None = None,
    ) -> None:
        """Create a client.

        :param settings: The app settings.
        :param access_token: The access token to send, if any.
        :param http: Optional HTTP client; the caller closes it.
        :param limiter: Optional request limiter; defaults to the shared one.
        :param device: The device profile of the account this client acts for. Its platform
            decides the client id, the user agent and the app version sent. Without one, the
            client picks an iPhone profile and keeps it for its lifetime.
        """
        self._settings = settings
        self.device = device or pick_device_profile()
        self.access_token = access_token
        self.reauthorize: Callable[[], Awaitable[None]] | None = None
        self._reauthorized = False
        # Used when the device profile has no installation id, which only happens outside a
        # linked account.
        self._fallback_installation_id = str(uuid.uuid4())
        self._owns_http = http is None
        self._http = http or httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)
        self._limiter = limiter or shared_limiter(
            settings.ah_requests_per_second,
            settings.ah_request_jitter,
            settings.ah_request_pauses,
        )

    def __repr__(self) -> str:
        return f"AHClient(api_base={self._settings.ah_api_base!r})"

    async def aclose(self) -> None:
        """Close the HTTP client if this object created it."""
        if self._owns_http:
            await self._http.aclose()

    def _app_version(self) -> str:
        if self.device.platform == "android":
            return self._settings.ah_android_client_version
        return self._settings.ah_client_version

    def _headers(
        self, kind: RequestKind, body: Any = None, store_id: int | None = None
    ) -> dict[str, str]:
        """Build the headers the Albert Heijn app sends for a kind of request.

        The iOS headers are the ones known from the iOS client. The Android headers are
        copied from captured traffic of Android app 9.49.0. Ids that the app makes fresh for
        each request are generated here for each call. Accept-Encoding and Connection are
        left to httpx.

        A GraphQL request for a store carries the store as the app's favourite store
        (x-favorite-store-id) and the shopping intent Store, as the app does in store mode;
        AH then answers questions about that store's range.

        :param kind: graphql for the GraphQL endpoint, token for the unauthorized token
            endpoints, rest for the other authorized endpoints.
        :param body: The JSON body, which the Android GraphQL cache headers are derived from.
        :param store_id: The AH store a GraphQL request asks about, if any.
        :return: The headers.
        """
        version = self._app_version()
        headers = {
            "User-Agent": self._settings.ah_user_agent or self.device.user_agent(version),
            "x-client-name": self.device.client_id,
            "x-client-version": version,
        }
        store = store_id is not None and kind == "graphql"
        if self.device.platform == "ios":
            headers["x-application"] = "AHWEBSHOP"
            headers["Content-Type"] = "application/json"
            headers["Accept"] = "application/json"
            headers["Accept-Language"] = "nl-NL"
            if kind != "token" and self.access_token:
                headers["Authorization"] = f"Bearer {self.access_token}"
            if store:
                headers["x-shopping-intent"] = "Store"
                headers["x-favorite-store-id"] = str(store_id)
            return headers
        headers["X-Fraud-Detection-Installation-Id"] = (
            self.device.installation_id or self._fallback_installation_id
        )
        if kind == "token":
            # The captured token request carries no client headers, but the code exchange and
            # refresh have always sent them and AH accepts them.
            headers["X-Application"] = "AHWEBSHOP"
            headers["Content-Type"] = "application/json; charset=UTF-8"
            return headers
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        headers["X-Accept-Language"] = "nl-NL"
        headers["X-Shopping-Intent"] = "Store" if store else "Online"
        headers["Content-Type"] = "application/json"
        if kind == "graphql":
            headers["X-Locale"] = "nl_NL"
            headers["x-client-platform-type"] = "App"
            if store:
                headers["x-favorite-store-id"] = str(store_id)
            headers.update(_apollo_headers(body))
        else:
            # Only the Android app's REST calls are captured, and they use different client
            # header names than its GraphQL calls.
            del headers["x-client-name"], headers["x-client-version"]
            headers["X-Clientname"] = "Appie"
            headers["X-Clientversion"] = version
            headers["X-Application"] = "AHWEBSHOP"
            headers["Deliver-Errors-In-Json"] = "true"
            headers["Accept"] = "application/json"
            headers["X-Correlation-Id"] = f"unknown-{uuid.uuid4()}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Params = None,
        kind: RequestKind = "rest",
        attempts: int = MAX_ATTEMPTS,
        attempt_seconds: float = REQUEST_TIMEOUT_SECONDS,
        secrets: Iterable[str] = (),
        store_id: int | None = None,
    ) -> Any:
        """Send a request, renewing the access token once when AH rejects it.

        :param secrets: Values sent in the body that error details must never contain.
        :param store_id: The AH store a GraphQL request asks about, if any.
        :return: The decoded JSON body.
        :raises AHAuthError: If AH rejects the token, or the token after renewing it.
        :raises AHUnavailable: If every attempt timed out, failed or got 429 or 5xx.
        :raises AHError: If AH answers with another error or a body that is not JSON.
        """
        try:
            return await self._send(
                method, path, json, params, kind, attempts, attempt_seconds, secrets, store_id
            )
        except AHAuthError:
            if kind == "token" or self.reauthorize is None or self._reauthorized:
                raise
        self._reauthorized = True
        await self.reauthorize()
        return await self._send(
            method, path, json, params, kind, attempts, attempt_seconds, secrets, store_id
        )

    async def _send(
        self,
        method: str,
        path: str,
        json: Any,
        params: Params,
        kind: RequestKind,
        attempts: int,
        attempt_seconds: float,
        secrets: Iterable[str],
        store_id: int | None = None,
    ) -> Any:
        url = f"{self._settings.ah_api_base}{path}"
        query = httpx.QueryParams(_as_pairs(params))
        hidden = [*secrets, *([self.access_token] if self.access_token else [])]
        last_problem = "no attempt made"
        last_status: int | None = None
        for attempt in range(attempts):
            if attempt:
                await asyncio.sleep(
                    BACKOFF_SECONDS[attempt - 1] + random.uniform(0, MAX_JITTER_SECONDS)
                )
            await self._limiter.acquire()
            try:
                response = await self._http.request(
                    method,
                    url,
                    json=json,
                    params=query,
                    headers=self._headers(kind, json, store_id),
                    timeout=attempt_seconds,
                )
            except httpx.TimeoutException:
                last_problem, last_status = "timeout", None
                continue
            except httpx.TransportError as exc:
                last_problem, last_status = f"transport error {type(exc).__name__}", None
                continue
            status = response.status_code
            if status == 429 or status >= 500:
                last_problem, last_status = f"HTTP {status}", status
                continue
            code, message = _error_fields(response, hidden)
            earlier = last_problem if attempt else None
            if _token_rejected(kind, status, code):
                raise AHAuthError(
                    f"AH rejected the token (HTTP {status})",
                    status=status,
                    code=code,
                    detail=message,
                    earlier=earlier,
                )
            if status >= 400:
                raise AHError(
                    f"AH request to {path} failed with HTTP {status}",
                    status=status,
                    code=code,
                    detail=message,
                    earlier=earlier,
                )
            try:
                return response.json()
            except ValueError as exc:
                raise AHError(f"AH response from {path} was not JSON", status=status) from exc
        raise AHUnavailable(
            f"AH request to {path} failed after {attempts} attempts ({last_problem})",
            status=last_status,
            detail=last_problem,
        )

    def _token_set(self, payload: Mapping[str, Any]) -> TokenSet:
        try:
            expires_in = int(payload["expires_in"])
            access_token = payload["access_token"]
            refresh_token = payload["refresh_token"]
        except (KeyError, TypeError, ValueError) as exc:
            raise AHError("AH token response had an unexpected shape") from exc
        member_id = payload.get("member_id")
        return TokenSet(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=datetime.now(UTC) + timedelta(seconds=expires_in),
            member_id=None if member_id is None else str(member_id),
        )

    async def exchange_code(self, code: str) -> TokenSet:
        """Exchange a login authorization code for tokens.

        The request never carries the client's access token. It is tried EXCHANGE_ATTEMPTS
        times with a timeout of EXCHANGE_TIMEOUT_SECONDS each, so a user waiting on it gets
        an answer quickly. AH only accepts a code made for the client id of the device's
        platform.

        :param code: The code from the AH login redirect.
        :return: The new tokens.
        :raises AHUnavailable: If AH could not be reached or kept answering 429 or 5xx.
        :raises AHError: If AH refuses the code.
        """
        payload = await self._request(
            "POST",
            "/mobile-auth/v1/auth/token",
            json={"clientId": self.device.client_id, "code": code},
            kind="token",
            attempts=EXCHANGE_ATTEMPTS,
            attempt_seconds=EXCHANGE_TIMEOUT_SECONDS,
            secrets=(code,),
        )
        return self._token_set(payload)

    async def anonymous_token(self) -> TokenSet:
        """Get the tokens of a new anonymous session, which belongs to no member.

        The request never carries an access token. It has a refresh token like a member's
        session, which refresh renews.

        :return: The new tokens, with no member id.
        :raises AHUnavailable: If AH could not be reached or kept answering 429 or 5xx.
        :raises AHError: If AH refuses the request.
        """
        payload = await self._request(
            "POST",
            "/mobile-auth/v1/auth/token/anonymous",
            json={"clientId": self.device.client_id},
            kind="token",
        )
        return self._token_set(payload)

    async def refresh(self, refresh_token: str) -> TokenSet:
        """Get new tokens. The refresh token rotates, so keep the returned one.

        The request never carries the client's access token: a refresh happens when that token
        is expired or rejected, and AH may refuse a request that still sends it.

        :param refresh_token: The current refresh token.
        :return: The new tokens.
        :raises AHAuthError: If AH no longer accepts the refresh token: HTTP 401, or an error
            code of REJECTED_TOKEN_CODES.
        :raises AHUnavailable: If AH could not be reached or kept answering 429 or 5xx.
        :raises AHError: If AH refuses the refresh for another reason.
        """
        payload = await self._request(
            "POST",
            "/mobile-auth/v1/auth/token/refresh",
            json={"clientId": self.device.client_id, "refreshToken": refresh_token},
            kind="token",
            secrets=(refresh_token,),
        )
        return self._token_set(payload)

    async def graphql(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        store_id: int | None = None,
    ) -> dict[str, Any]:
        """Run a GraphQL query.

        :param query: The query text.
        :param variables: Optional query variables.
        :param store_id: The AH store the query asks about, sent as the favourite store.
        :return: The data part of the response.
        :raises AHGraphQLError: If the response contains errors.
        """
        data, errors = await self.graphql_with_errors(query, variables, store_id=store_id)
        if errors:
            first = errors[0]
            message = first.get("message") if isinstance(first, dict) else None
            raise AHGraphQLError(str(message or "unknown GraphQL error"))
        return data

    async def graphql_with_errors(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        store_id: int | None = None,
    ) -> tuple[dict[str, Any], list[Any]]:
        """Run a GraphQL query and keep the data AH sent next to its errors.

        AH answers the fields it could resolve even when others fail, so the result of a
        query of many aliases is still usable when some of them fail.

        :param query: The query text.
        :param variables: Optional query variables.
        :param store_id: The AH store the query asks about, sent as the favourite store.
        :return: The data part of the response (empty when there is none) and its errors.
        """
        body: dict[str, Any] = {"query": query}
        if variables is not None:
            body["variables"] = variables
        payload = await self._request(
            "POST", "/graphql", json=body, kind="graphql", store_id=store_id
        )
        errors = payload.get("errors") if isinstance(payload, dict) else None
        data = payload.get("data") if isinstance(payload, dict) else None
        return (
            data if isinstance(data, dict) else {},
            errors if isinstance(errors, list) else [],
        )

    async def get_json(self, path: str, params: Params = None) -> Any:
        """Fetch JSON from a REST path.

        :param path: Path starting with a slash, relative to the API base.
        :param params: Optional query parameters.
        :return: The decoded JSON body.
        """
        return await self._request("GET", path, params=params)


_OPERATION_NAME = re.compile(r"\b(?:query|mutation)\s+(\w+)")


def _apollo_headers(body: Any) -> dict[str, str]:
    """Build the Apollo headers the Android app adds to a GraphQL request.

    :param body: The GraphQL request body.
    :return: The headers; the operation name is left out when the query has none.
    """
    query = body.get("query", "") if isinstance(body, dict) else ""
    headers = {
        "Accept": (
            "multipart/mixed;deferSpec=20220824, application/graphql-response+json,"
            " application/json"
        ),
        "X-Apollo-Expire-Timeout": "3600000",
        "X-Apollo-Cache-Do-Not-Store": "true",
        "X-Apollo-Cache-Operation-Type": "mutation"
        if query.lstrip().startswith("mutation")
        else "query",
        "X-Apollo-Cache-Fetch-Policy": "NETWORK_ONLY",
        "X-Apollo-Cache-Key": hashlib.md5(
            jsonlib.dumps(body, sort_keys=True).encode(), usedforsecurity=False
        ).hexdigest(),
    }
    match = _OPERATION_NAME.search(query)
    if match:
        headers["X-Apollo-Operation-Name"] = match.group(1)
    return headers


def _token_rejected(kind: RequestKind, status: int, code: str | None) -> bool:
    """Tell whether an answer means AH does not accept the token sent.

    :param kind: The kind of request.
    :param status: The HTTP status.
    :param code: AH's error code, if any.
    :return: True for HTTP 401 or error code INVALID_TOKEN; for a token request also for
        HTTP 400 or 403 with an error code of REJECTED_TOKEN_CODES.
    """
    if status == 401 or code == "INVALID_TOKEN":
        return True
    return kind == "token" and status in (400, 403) and (code or "").lower() in REJECTED_TOKEN_CODES


def _error_fields(
    response: httpx.Response, secrets: Sequence[str]
) -> tuple[str | None, str | None]:
    """Return AH's error code and error message from a response body, without tokens.

    The code is the first text of reason, error and code; the message the first text of
    message, error_description and detail. Each value has the given secrets and anything
    that looks like a token replaced, and is cut to MAX_DETAIL_CHARS.

    :param response: The response.
    :param secrets: Values that must not appear in the result.
    :return: The code and the message, each None when the body has none.
    """
    try:
        body = response.json()
    except ValueError:
        return None, None
    if not isinstance(body, dict):
        return None, None

    def first(*keys: str) -> str | None:
        for key in keys:
            value = body.get(key)
            if isinstance(value, str) and value:
                return redact(value, secrets)[:MAX_DETAIL_CHARS]
        return None

    return first("reason", "error", "code"), first("message", "error_description", "detail")


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """Replace secrets and anything that looks like a token in a text.

    :param text: The text.
    :param secrets: Exact values to replace; values shorter than MIN_SECRET_CHARS, which no
        real token is, are left to the token pattern so they do not cut up ordinary words.
    :return: The text with each replaced value written as [redacted].
    """
    for secret in secrets:
        if len(secret) >= MIN_SECRET_CHARS:
            text = text.replace(secret, "[redacted]")
    return _TOKEN_LIKE.sub("[redacted]", text)


def _as_pairs(params: Params) -> list[tuple[str, str | int | float | bool | None]]:
    if params is None:
        return []
    items = params.items() if isinstance(params, Mapping) else params
    return [(key, value) for key, value in items]
