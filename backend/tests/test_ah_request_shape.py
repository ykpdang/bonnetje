"""Request headers per platform and request kind, and the spacing of requests."""

import asyncio
import random
import statistics
from typing import Any

import httpx
import pytest
import respx
from cryptography.fernet import Fernet

from bonnetje.ah.client import AHClient, RateLimiter
from bonnetje.ah.device import DeviceProfile
from bonnetje.config import Settings

GRAPHQL_URL = "https://api.ah.nl/graphql"
REFRESH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/refresh"
REST_URL = "https://api.ah.nl/mobile-services/x"

INSTALLATION_ID = "11111111-2222-4333-8444-555555555555"
IPHONE = DeviceProfile("iPhone15,2", "18.7", "ios", INSTALLATION_ID)
ANDROID = DeviceProfile("Google Pixel 8", "16", "android", INSTALLATION_ID)
# The iOS headers are the ones known from the iOS client; the Android headers below are
# copied from captured Android app traffic.
IOS = {
    "user-agent",
    "x-client-name",
    "x-client-version",
    "x-application",
    "content-type",
    "accept",
    "accept-language",
}
COMMON = {
    "user-agent",
    "x-fraud-detection-installation-id",
    "x-accept-language",
    "x-shopping-intent",
    "authorization",
    "content-type",
}
APOLLO = {
    "x-apollo-operation-name",
    "x-apollo-expire-timeout",
    "x-apollo-cache-do-not-store",
    "x-apollo-cache-operation-type",
    "x-apollo-cache-fetch-policy",
    "x-apollo-cache-key",
}


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
    )


def make_client(settings: Settings, device: DeviceProfile) -> AHClient:
    return AHClient(settings, access_token="t", device=device, limiter=RateLimiter(10000))


def sent_names(request: httpx.Request) -> set[str]:
    """Names of the headers the client set, without those httpx manages itself."""
    managed = {"host", "content-length", "accept-encoding", "connection"}
    return set(request.headers) - managed


@respx.mock
async def test_android_graphql_headers(settings: Settings) -> None:
    route = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings, ANDROID)
    await client.graphql("query Things { x }")
    request = route.calls.last.request
    assert sent_names(request) == (
        COMMON
        | APOLLO
        | {
            "accept",
            "x-locale",
            "x-client-name",
            "x-client-version",
            "x-client-platform-type",
        }
    )
    assert request.headers["x-apollo-operation-name"] == "Things"
    assert request.headers["accept"] == (
        "multipart/mixed;deferSpec=20220824, application/graphql-response+json, application/json"
    )
    assert request.headers["x-client-platform-type"] == "App"
    assert request.headers["x-shopping-intent"] == "Online"
    assert request.headers["x-accept-language"] == "nl-NL"
    assert request.headers["x-client-version"] == "9.49.0"
    assert request.headers["user-agent"] == (
        "Appie/9.49.0 (Android 16-API36; Android; Google Pixel 8)"
    )
    assert "x-application" not in request.headers
    assert "x-favorite-store-id" not in request.headers
    await client.aclose()


@respx.mock
async def test_android_graphql_for_a_store_shops_in_that_store(settings: Settings) -> None:
    route = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings, ANDROID)
    await client.graphql("query { x }", store_id=1001)
    request = route.calls.last.request
    assert request.headers["x-favorite-store-id"] == "1001"
    assert request.headers["x-shopping-intent"] == "Store"
    assert sent_names(request) == (
        COMMON
        | (APOLLO - {"x-apollo-operation-name"})
        | {
            "accept",
            "x-locale",
            "x-client-name",
            "x-client-version",
            "x-client-platform-type",
            "x-favorite-store-id",
        }
    )
    await client.aclose()


@respx.mock
async def test_ios_graphql_headers(settings: Settings) -> None:
    route = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings, IPHONE)
    await client.graphql("query { x }")
    request = route.calls.last.request
    assert sent_names(request) == IOS | {"authorization"}
    assert request.headers["accept"] == "application/json"
    assert request.headers["accept-language"] == "nl-NL"
    await client.aclose()


@respx.mock
async def test_ios_graphql_for_a_store_adds_the_store_headers_only(settings: Settings) -> None:
    route = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings, IPHONE)
    await client.graphql("query { x }", store_id=1001)
    request = route.calls.last.request
    store = {"x-favorite-store-id", "x-shopping-intent"}
    assert sent_names(request) == IOS | {"authorization"} | store
    assert request.headers["x-favorite-store-id"] == "1001"
    assert request.headers["x-shopping-intent"] == "Store"
    await client.aclose()


@respx.mock
async def test_graphql_with_errors_keeps_the_data_next_to_the_errors(settings: Settings) -> None:
    respx.post(GRAPHQL_URL).respond(
        200, json={"data": {"p0": {"a": 1}, "p1": None}, "errors": [{"path": ["p1"]}]}
    )
    client = make_client(settings, IPHONE)
    data, errors = await client.graphql_with_errors("query { x }")
    assert data == {"p0": {"a": 1}, "p1": None}
    assert errors == [{"path": ["p1"]}]
    await client.aclose()


@respx.mock
async def test_android_token_headers(settings: Settings) -> None:
    route = respx.post(REFRESH_URL).respond(
        200, json={"access_token": "a", "refresh_token": "r", "expires_in": 10}
    )
    client = make_client(settings, ANDROID)
    await client.refresh("r")
    request = route.calls.last.request
    # The Android app sends no Accept on token calls, so httpx's own */* goes out.
    assert sent_names(request) == {
        "user-agent",
        "x-fraud-detection-installation-id",
        "x-application",
        "x-client-name",
        "x-client-version",
        "content-type",
        "accept",
    }
    assert request.headers["accept"] == "*/*"
    assert request.headers["x-application"] == "AHWEBSHOP"
    assert request.headers["x-fraud-detection-installation-id"] == INSTALLATION_ID
    await client.aclose()


@respx.mock
async def test_ios_token_headers(settings: Settings) -> None:
    route = respx.post(REFRESH_URL).respond(
        200, json={"access_token": "a", "refresh_token": "r", "expires_in": 10}
    )
    client = make_client(settings, IPHONE)
    await client.refresh("r")
    assert sent_names(route.calls.last.request) == IOS
    await client.aclose()


@respx.mock
async def test_android_rest_headers_and_fresh_ids(settings: Settings) -> None:
    route = respx.get(REST_URL).respond(200, json={})
    client = make_client(settings, ANDROID)
    await client.get_json("/mobile-services/x")
    await client.get_json("/mobile-services/x")
    first, second = (call.request for call in route.calls)
    assert sent_names(first) == COMMON | {
        "accept",
        "x-clientname",
        "x-clientversion",
        "x-application",
        "deliver-errors-in-json",
        "x-correlation-id",
    }
    assert first.headers["x-correlation-id"].startswith("unknown-")
    assert first.headers["x-correlation-id"] != second.headers["x-correlation-id"]
    # The installation id belongs to the account, not to the request.
    assert first.headers["x-fraud-detection-installation-id"] == INSTALLATION_ID
    assert second.headers["x-fraud-detection-installation-id"] == INSTALLATION_ID
    await client.aclose()


@respx.mock
async def test_ios_rest_headers(settings: Settings) -> None:
    route = respx.get(REST_URL).respond(200, json={})
    client = make_client(settings, IPHONE)
    await client.get_json("/mobile-services/x")
    assert sent_names(route.calls.last.request) == IOS | {"authorization"}
    await client.aclose()


@respx.mock
async def test_client_without_an_installation_id_keeps_one_of_its_own(
    settings: Settings,
) -> None:
    route = respx.get(REST_URL).respond(200, json={})
    bare = DeviceProfile("Google Pixel 8", "16", "android")
    ids = set()
    for _ in range(2):
        client = make_client(settings, bare)
        await client.get_json("/mobile-services/x")
        await client.get_json("/mobile-services/x")
        first, second = (call.request for call in route.calls[-2:])
        assert (
            first.headers["x-fraud-detection-installation-id"]
            == (second.headers["x-fraud-detection-installation-id"])
        )
        ids.add(first.headers["x-fraud-detection-installation-id"])
        await client.aclose()
    assert len(ids) == 2


@respx.mock
async def test_apollo_cache_key_differs_per_request(settings: Settings) -> None:
    route = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings, ANDROID)
    await client.graphql("query A($i: Int) { x }", {"i": 1})
    await client.graphql("query A($i: Int) { x }", {"i": 2})
    first, second = (call.request for call in route.calls)
    assert first.headers["x-apollo-cache-key"] != second.headers["x-apollo-cache-key"]
    assert "x-apollo-operation-id" not in first.headers
    await client.aclose()


@respx.mock
async def test_apollo_operation_name_left_out_without_one(settings: Settings) -> None:
    route = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
    client = make_client(settings, ANDROID)
    await client.graphql("{ x }")
    assert "x-apollo-operation-name" not in route.calls.last.request.headers
    await client.aclose()


class FakeTime:
    """A clock that only moves when the limiter sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.now += delay


async def request_starts(
    monkeypatch: pytest.MonkeyPatch, limiter_args: dict[str, Any], requests: int, rate: float
) -> list[float]:
    fake = FakeTime()
    monkeypatch.setattr(asyncio, "sleep", fake.sleep)
    limiter = RateLimiter(rate, rng=random.Random(7), clock=fake.clock, **limiter_args)
    starts = []
    for _ in range(requests):
        await limiter.acquire()
        starts.append(fake.now)
    return starts


def gaps_of(starts: list[float]) -> list[float]:
    return [later - earlier for earlier, later in zip(starts, starts[1:], strict=False)]


async def test_gaps_stay_in_bounds_and_keep_the_mean_without_pauses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = await request_starts(monkeypatch, {"jitter": 0.5, "pauses": False}, 5000, 2.0)
    gaps = gaps_of(starts)
    assert min(gaps) >= 0.5 * 0.5 - 1e-9
    assert max(gaps) <= 1.8 * 0.5 + 1e-9
    assert len({round(gap, 6) for gap in gaps}) > 100
    assert statistics.mean(gaps) == pytest.approx(0.5, rel=0.02)


async def test_no_jitter_spaces_evenly(monkeypatch: pytest.MonkeyPatch) -> None:
    starts = await request_starts(monkeypatch, {"jitter": 0.0, "pauses": False}, 50, 4.0)
    assert gaps_of(starts) == pytest.approx([0.25] * 49)


async def test_pauses_happen_and_the_average_rate_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = await request_starts(monkeypatch, {"jitter": 0.5, "pauses": True}, 5000, 2.0)
    gaps = gaps_of(starts)
    assert any(gap > 1.8 * 0.5 + 1e-9 for gap in gaps)
    assert max(gaps) <= (1.8 + 8.0) * 0.5 + 1e-9
    assert min(gaps) >= 0.25 - 1e-9
    assert statistics.mean(gaps) == pytest.approx(0.5, rel=0.03)


def test_limiter_rejects_bad_settings() -> None:
    with pytest.raises(ValueError, match="positive"):
        RateLimiter(0)
    with pytest.raises(ValueError, match="jitter"):
        RateLimiter(2, jitter=1.0)
