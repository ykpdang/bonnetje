"""Symmetric encryption for secrets stored in the database."""

from cryptography.fernet import Fernet

from bonnetje.config import get_settings


def _fernet() -> Fernet:
    return Fernet(get_settings().token_encryption_key.encode())


def encrypt(plain: str) -> str:
    """Encrypt a string with the configured Fernet key.

    :param plain: The text to protect.
    :return: The URL-safe encrypted token.
    """
    return _fernet().encrypt(plain.encode()).decode()


def decrypt(token: str) -> str:
    """Decrypt a token made by encrypt.

    :param token: The encrypted token.
    :return: The original text.
    :raises cryptography.fernet.InvalidToken: If the token is invalid or the key is wrong.
    """
    return _fernet().decrypt(token.encode()).decode()
