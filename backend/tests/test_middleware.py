"""Security headers and the request body limit."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from conftest import normal_env

from bonnetje.api.app import create_app
from bonnetje.config import get_settings

CSRF = {"X-Requested-With": "bonnetje"}
MB = 1024 * 1024


def _client(
    static_dir: Path | None = None, base_url: str = "http://localhost"
) -> httpx.AsyncClient:
    app = create_app(get_settings(), static_dir=static_dir)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base_url)


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BONNETJE_AUTH_MODE", "dev")
    get_settings.cache_clear()


def _directives(response: httpx.Response) -> dict[str, str]:
    policy = response.headers["content-security-policy"]
    pairs = (part.strip().split(" ", 1) for part in policy.split(";"))
    return {name: value for name, value in pairs}


@pytest.mark.usefixtures("dev")
async def test_security_headers_on_pages_and_api(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<!doctype html>")
    async with _client(tmp_path) as client:
        page = await client.get("/receipts")
        refused = await client.post("/api/households")
        missing = await client.get("/api/nope")
    for response in (page, refused, missing):
        directives = _directives(response)
        assert directives["default-src"] == "'self'"
        assert directives["script-src"] == "'self'"
        assert directives["img-src"] == "'self' data: https://static.ah.nl"
        assert directives["connect-src"] == "'self'"
        assert directives["frame-ancestors"] == "'none'"
        assert directives["base-uri"] == "'self'"
        assert directives["form-action"] == "'self'"
        assert directives["object-src"] == "'none'"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "same-origin"
        assert "camera=()" in response.headers["permissions-policy"]
        # The dev app is reached over http, so it must not insist on https.
        assert "strict-transport-security" not in response.headers


@pytest.mark.usefixtures("dev")
async def test_api_responses_are_not_stored(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<!doctype html>")
    async with _client(tmp_path) as client:
        api = await client.get("/api/nope")
        auth = await client.get("/auth/nope")
        page = await client.get("/receipts")
    assert api.headers["cache-control"] == "no-store"
    assert auth.headers["cache-control"] == "no-store"
    assert page.headers["cache-control"] == "no-cache"


@pytest.mark.usefixtures("dev")
@pytest.mark.parametrize(
    ("host", "status"),
    [("localhost:8000", 404), ("127.0.0.1", 404), ("spend.example", 403), ("", 403)],
)
async def test_dev_mode_answers_only_local_hosts(host: str, status: int) -> None:
    async with _client() as client:
        response = await client.get("/api/nope", headers={"host": host})
    assert response.status_code == status
    if status == 403:
        assert response.json()["detail"] == "dev_mode_local_only"


@pytest.mark.usefixtures("dev")
@pytest.mark.parametrize(
    ("host", "status"),
    [("laptop.vpn:8100", 404), ("100.64.1.2", 404), ("other.vpn", 403), ("localhost", 404)],
)
async def test_dev_mode_answers_listed_hosts(
    monkeypatch: pytest.MonkeyPatch, host: str, status: int
) -> None:
    monkeypatch.setenv("BONNETJE_DEV_ALLOWED_HOSTS", " Laptop.VPN , 100.64.1.2 ")
    get_settings.cache_clear()
    async with _client() as client:
        response = await client.get("/api/nope", headers={"host": host})
    assert response.status_code == status


async def test_normal_mode_answers_any_host(monkeypatch: pytest.MonkeyPatch) -> None:
    normal_env(monkeypatch)
    async with _client(base_url="https://spend.example") as client:
        assert (await client.get("/api/nope")).status_code == 404


async def test_hsts_when_public_url_is_https(monkeypatch: pytest.MonkeyPatch) -> None:
    normal_env(monkeypatch)
    async with _client(base_url="https://spend.example") as client:
        response = await client.get("/api/nope")
    assert response.headers["strict-transport-security"] == "max-age=31536000"


@pytest.mark.usefixtures("dev")
@pytest.mark.parametrize("path", ["/auth/local/login", "/auth/register", "/api/households"])
async def test_declared_body_over_limit_is_refused(path: str) -> None:
    async with _client() as client:
        response = await client.post(path, content=b"x" * (MB + 1), headers=CSRF)
    assert response.status_code == 413
    assert response.json()["detail"] == "payload_too_large"
    assert "content-security-policy" in response.headers


@pytest.mark.usefixtures("dev")
async def test_streamed_body_over_limit_is_refused() -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b"x" * (MB // 2)

    async with _client() as client:
        response = await client.post("/auth/local/login", content=chunks(), headers=CSRF)
    assert response.status_code == 413
    assert response.json()["detail"] == "payload_too_large"


@pytest.mark.usefixtures("dev")
async def test_body_under_limit_reaches_the_route() -> None:
    async with _client() as client:
        response = await client.post(
            "/auth/local/login",
            content=b"x" * (MB - 1),
            headers={**CSRF, "content-type": "application/json"},
        )
    assert response.status_code == 422


@pytest.mark.usefixtures("dev")
async def test_ah_link_route_takes_up_to_two_mb() -> None:
    async with _client() as client:
        small = await client.post("/api/ah-account/link", content=b"x" * (MB + 1), headers=CSRF)
        large = await client.post("/api/ah-account/link", content=b"x" * (2 * MB + 1), headers=CSRF)
    # Past the body limit, the route asks for a login.
    assert small.status_code == 401
    assert large.status_code == 413
    assert large.json()["detail"] == "payload_too_large"
