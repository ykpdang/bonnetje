import pytest
from cryptography.fernet import Fernet, InvalidToken

from bonnetje.config import get_settings
from bonnetje.crypto import decrypt, encrypt


def test_encrypt_roundtrip() -> None:
    token = encrypt("abc")
    assert token != "abc"
    assert decrypt(token) == "abc"


def test_decrypt_with_wrong_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    token = encrypt("abc")
    monkeypatch.setenv("BONNETJE_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    with pytest.raises(InvalidToken):
        decrypt(token)
