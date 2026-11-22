"""The sender with the real Apprise library, without sending anything."""

import apprise
import pytest

from bonnetje.notify import sender
from bonnetje.notify.guard import UrlRefused


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("ntfy://my-topic", "ntfy"),
        ("TGRAM://token/chat", "tgram"),
        ("no scheme here", "unknown"),
        ("://x", "unknown"),
    ],
)
def test_the_kind_is_the_scheme_only(url: str, kind: str) -> None:
    assert sender.url_kind(url) == kind


async def test_apprise_urls_are_checked_by_apprise() -> None:
    assert await sender.is_valid_url("ntfy://my-topic")
    assert await sender.is_valid_url("mailto://user:password@example.com")
    assert not await sender.is_valid_url("nonsense://x")
    assert not await sender.is_valid_url("file:///etc/passwd")
    assert not await sender.is_valid_url("")


@pytest.mark.parametrize(
    "url",
    [
        "ntfy://topic xml://10.0.0.5/x",
        "ntfy://topic,rsyslog://10.0.0.5",
        "ntfy://topic json://a@127.0.0.1@example.com/",
        "ntfy://topic\nntfy://other",
    ],
)
async def test_several_urls_in_one_target_are_refused(url: str) -> None:
    with pytest.raises(UrlRefused) as refused:
        await sender.load_target(url)
    assert refused.value.code == "one_url_per_target"
    assert not await sender.is_valid_url(url)


async def test_a_service_outside_the_allowlist_is_refused_whatever_the_text_says() -> None:
    with pytest.raises(UrlRefused) as refused:
        await sender.load_target("xml://example.com/x")
    assert refused.value.code == "scheme_not_allowed"
    assert await sender.load_target("NTFYS://topic") == "ntfys"


async def test_a_target_with_several_urls_is_not_sent(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level("WARNING", logger="bonnetje.notify")
    sent: list[object] = []
    monkeypatch.setattr(apprise.Apprise, "notify", lambda *_, **__: sent.append(1) or True)
    assert not await sender.send(
        "ntfy://topic xml://10.0.0.5/x", "title", "body", allow_private=True
    )
    assert sent == []
    assert "one_url_per_target" in caplog.text


@pytest.mark.parametrize("name", ["HTTPS_PROXY", "http_proxy", "ALL_PROXY"])
async def test_a_proxy_blocks_sends_under_the_address_rules(
    name: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("WARNING", logger="bonnetje.notify")
    sent: list[object] = []
    monkeypatch.setattr(apprise.Apprise, "notify", lambda *_, **__: sent.append(1) or True)
    monkeypatch.setenv(name, "http://proxy.example:3128")
    assert not await sender.send("ntfy://topic", "title", "body", allow_private=False)
    assert sent == []
    assert "proxy_configured" in caplog.text
    assert await sender.send("ntfy://topic", "title", "body", allow_private=True)
    assert sent == [1]


async def test_a_failed_send_returns_false_and_logs_no_url(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    assert not await sender.send("nonsense://tok3n", "title", "body", allow_private=False)
    assert "tok3n" not in caplog.text
    assert "nonsense" in caplog.text
