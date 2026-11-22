"""The one form in which usernames and emails are stored for login and compared."""

import unicodedata


def normalize_name(value: str) -> str:
    """Return the form of a username or email that logins and uniqueness compare.

    Surrounding spaces are removed, then the name is NFKC-normalised, case-folded and
    NFKC-normalised again, so names that differ only in case or in how a letter is encoded
    compare equal. Python's case folding is used everywhere, never Postgres' lower(), which
    treats some letters differently: "İsabel" folds to "i̇sabel" (an i with a combining dot),
    so it does not match the username "isabel".

    :param value: A username or email as typed.
    :return: The normalised name.
    """
    folded = unicodedata.normalize("NFKC", value.strip()).casefold()
    return unicodedata.normalize("NFKC", folded)


def normalize_optional(value: str | None) -> str | None:
    """Return the normalised form of a name that may be missing.

    :param value: A username or email, or None.
    :return: The normalised name, or None.
    """
    return None if value is None else normalize_name(value)
