from pathlib import Path

import httpx
import pytest

from bonnetje.api.app import create_app
from bonnetje.config import get_settings

INDEX = "<!doctype html><title>spa</title>"


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(INDEX)
    (tmp_path / "assets" / "x.js").write_text("console.log(1)")
    (tmp_path / "sw.js").write_text("self.skipWaiting()")
    (tmp_path / "manifest.webmanifest").write_text('{"name": "bonnetje"}')
    (tmp_path / "big.txt").write_text("a" * 5000)
    return tmp_path


@pytest.fixture
async def client(
    static_dir: Path, app_db: None, monkeypatch: pytest.MonkeyPatch
) -> httpx.AsyncClient:
    monkeypatch.setenv("BONNETJE_AUTH_MODE", "dev")
    get_settings.cache_clear()
    app = create_app(get_settings(), static_dir=static_dir)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost")


async def test_spa_fallback(client: httpx.AsyncClient) -> None:
    for path in ("/receipts/12", "/invite/abc", "/"):
        response = await client.get(path)
        assert response.status_code == 200
        assert response.text == INDEX
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"


async def test_api_404_stays_json(client: httpx.AsyncClient) -> None:
    for path in ("/api/nope", "/auth/nope"):
        response = await client.get(path)
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")


async def test_asset_served(client: httpx.AsyncClient) -> None:
    response = await client.get("/assets/x.js")
    assert response.status_code == 200
    assert response.text == "console.log(1)"
    assert "javascript" in response.headers["content-type"]
    assert "immutable" in response.headers["cache-control"]


async def test_missing_asset_is_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/assets/missing.js")
    assert response.status_code == 404


async def test_service_worker_and_manifest(client: httpx.AsyncClient) -> None:
    sw = await client.get("/sw.js")
    assert sw.status_code == 200
    assert "javascript" in sw.headers["content-type"]
    assert sw.headers["cache-control"] == "no-cache"
    manifest = await client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")


async def test_path_traversal_serves_index(client: httpx.AsyncClient) -> None:
    response = await client.get("/..%2f..%2fetc/passwd")
    assert response.status_code == 200
    assert response.text == INDEX


async def test_null_byte_path_serves_index(client: httpx.AsyncClient) -> None:
    response = await client.get("/foo%00bar")
    assert response.status_code == 200
    assert response.text == INDEX


async def test_gzip(client: httpx.AsyncClient) -> None:
    response = await client.get("/big.txt", headers={"Accept-Encoding": "gzip"})
    assert response.headers["content-encoding"] == "gzip"
    assert response.text == "a" * 5000


async def test_healthz(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
