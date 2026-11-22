"""Tests for the per-account device profile and the headers built from it."""

import json
import random
import re
from typing import Any

import httpx
import pytest
import respx
from cryptography.fernet import Fernet

from bonnetje.ah.client import AHClient, RateLimiter
from bonnetje.ah.device import (
    ANDROID_API_LEVELS,
    ANDROID_DEVICES,
    CLIENT_IDS,
    IOS_DEVICES,
    DeviceProfile,
    pick_device_profile,
    to_platform,
)
from bonnetje.config import Settings

GRAPHQL_URL = "https://api.ah.nl/graphql"
TOKEN_URL = "https://api.ah.nl/mobile-auth/v1/auth/token"
REFRESH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/refresh"
TOKENS = {"access_token": "a", "refresh_token": "r", "expires_in": 600}
IOS_AGENT = re.compile(
    r"^Appie/(\S+) \((iPhone\d+,\d+); iPhone; CPU OS (\d+)_(\d+) like Mac OS X\)$"
)
ANDROID_AGENT = re.compile(r"^Appie/(\S+) \(Android (\d+)-API(\d+); Android; (.+)\)$")


def make_settings(**extra: Any) -> Settings:
    return Settings(
        database_url="postgresql+asyncpg://x:y@db/ah",
        session_secret="s" * 32,
        token_encryption_key=Fernet.generate_key().decode(),
        **extra,
    )


def test_every_listed_iphone_is_a_valid_user_agent() -> None:
    for model, versions in IOS_DEVICES.items():
        assert re.fullmatch(r"iPhone\d+,\d+", model)
        assert versions
        for ios in versions:
            agent = DeviceProfile(model, ios).user_agent("9.28")
            match = IOS_AGENT.match(agent)
            assert match is not None, agent
            assert match.group(1) == "9.28"
            assert match.group(2) == model
            assert f"{match.group(3)}.{match.group(4)}" == ios


def test_every_listed_android_phone_is_a_valid_user_agent() -> None:
    for model, versions in ANDROID_DEVICES.items():
        manufacturer, _, name = model.partition(" ")
        assert manufacturer and name, model
        assert versions
        for version in versions:
            agent = DeviceProfile(model, version, "android").user_agent("9.27")
            match = ANDROID_AGENT.match(agent)
            assert match is not None, agent
            assert match.group(1) == "9.27"
            assert match.group(2) == version
            assert int(match.group(3)) == ANDROID_API_LEVELS[version]
            assert match.group(4) == model


def test_android_api_levels_follow_the_android_version() -> None:
    assert ANDROID_API_LEVELS["14"] == 34
    assert ANDROID_API_LEVELS["15"] == 35
    assert ANDROID_API_LEVELS["16"] == 36


@pytest.mark.parametrize(
    ("platform", "devices"), [("ios", IOS_DEVICES), ("android", ANDROID_DEVICES)]
)
def test_pick_only_returns_listed_pairs_of_the_platform(
    platform: str, devices: dict[str, tuple[str, ...]]
) -> None:
    rng = random.Random(1)
    picked = {pick_device_profile(to_platform(platform), rng) for _ in range(300)}
    assert all(profile.platform == platform for profile in picked)
    assert all(profile.os_version in devices[profile.model] for profile in picked)
    assert len(picked) > 3


def test_pick_defaults_to_an_iphone() -> None:
    assert pick_device_profile().platform == "ios"


def test_user_agent_uses_the_given_app_version() -> None:
    assert DeviceProfile("iPhone17,3", "26.1").user_agent("9.30") == (
        "Appie/9.30 (iPhone17,3; iPhone; CPU OS 26_1 like Mac OS X)"
    )
    assert DeviceProfile("Google Pixel 9", "16", "android").user_agent("9.30") == (
        "Appie/9.30 (Android 16-API36; Android; Google Pixel 9)"
    )


def test_client_ids_per_platform() -> None:
    assert CLIENT_IDS == {"ios": "appie-ios", "android": "appie-android"}
    assert DeviceProfile("iPhone17,3", "26.1").client_id == "appie-ios"
    assert DeviceProfile("Google Pixel 9", "16", "android").client_id == "appie-android"


def test_to_platform_refuses_unknown_values() -> None:
    assert to_platform("android") == "android"
    with pytest.raises(ValueError, match="windows"):
        to_platform("windows")


async def sent_headers(settings: Settings, device: DeviceProfile | None) -> httpx.Headers:
    with respx.mock:
        route = respx.post(GRAPHQL_URL).respond(200, json={"data": {}})
        client = AHClient(settings, access_token="t", device=device, limiter=RateLimiter(10000))
        await client.graphql("query { x }")
        await client.graphql("query { y }")
        await client.aclose()
        first, second = (call.request.headers for call in route.calls)
        assert first["user-agent"] == second["user-agent"]
        return first


async def test_iphone_sends_its_user_agent_and_the_ios_version() -> None:
    settings = make_settings(ah_client_version="9.31", ah_android_client_version="9.20")
    headers = await sent_headers(settings, DeviceProfile("iPhone15,2", "18.6"))
    assert headers["user-agent"] == "Appie/9.31 (iPhone15,2; iPhone; CPU OS 18_6 like Mac OS X)"
    assert headers["x-client-name"] == "appie-ios"
    assert headers["x-client-version"] == "9.31"
    assert headers["x-application"] == "AHWEBSHOP"


async def test_android_sends_its_user_agent_and_the_android_version() -> None:
    settings = make_settings(ah_client_version="9.31", ah_android_client_version="9.20")
    headers = await sent_headers(settings, DeviceProfile("samsung SM-S921B", "15", "android"))
    assert headers["user-agent"] == "Appie/9.20 (Android 15-API35; Android; samsung SM-S921B)"
    assert headers["x-client-name"] == "appie-android"
    assert headers["x-client-version"] == "9.20"
    assert "x-application" not in headers


async def test_client_without_a_device_keeps_one_listed_iphone() -> None:
    settings = make_settings()
    headers = await sent_headers(settings, None)
    match = IOS_AGENT.match(headers["user-agent"])
    assert match is not None
    assert match.group(1) == settings.ah_client_version == headers["x-client-version"]
    assert f"{match.group(3)}.{match.group(4)}" in IOS_DEVICES[match.group(2)]


@pytest.mark.parametrize(
    ("device", "client_id"),
    [
        (DeviceProfile("iPhone15,2", "18.7"), "appie-ios"),
        (DeviceProfile("Google Pixel 8", "16", "android"), "appie-android"),
    ],
)
async def test_exchange_and_refresh_send_the_platforms_client_id(
    device: DeviceProfile, client_id: str
) -> None:
    with respx.mock:
        exchange = respx.post(TOKEN_URL).respond(200, json=TOKENS)
        refresh = respx.post(REFRESH_URL).respond(200, json=TOKENS)
        client = AHClient(make_settings(), device=device, limiter=RateLimiter(10000))
        await client.exchange_code("code")
        await client.refresh("r")
        await client.aclose()
    assert json.loads(exchange.calls.last.request.content)["clientId"] == client_id
    assert json.loads(refresh.calls.last.request.content)["clientId"] == client_id
    for call in (exchange, refresh):
        assert call.calls.last.request.headers["x-client-name"] == client_id
        assert call.calls.last.request.headers["x-application"] == "AHWEBSHOP"


async def test_user_agent_override_wins_for_every_device() -> None:
    settings = make_settings(ah_user_agent="Debug/1")
    for device in (
        DeviceProfile("iPhone15,2", "18.6"),
        DeviceProfile("Google Pixel 8", "16", "android"),
    ):
        headers = await sent_headers(settings, device)
        assert headers["user-agent"] == "Debug/1"


def test_empty_override_counts_as_unset() -> None:
    assert make_settings(ah_user_agent="").ah_user_agent is None
