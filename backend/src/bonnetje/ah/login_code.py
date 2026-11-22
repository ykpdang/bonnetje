"""Extract the AH login code from text the user pasted.

The text is never logged or stored; this module only returns the code.
"""

import re
from urllib.parse import unquote

_UUID = r"[0-9a-fA-F-]{36}"
_CODE_IN_URL = re.compile(rf"login-exit\?code=({_UUID})")
_BARE_UUID = re.compile(rf"^{_UUID}$")


class NoCodeFound(Exception):
    """The pasted text contains no login code."""


def find_login_code(text: str) -> str:
    """Find the newest login code in pasted text.

    :param text: A bare code or text containing a login-exit URL with a code
        query parameter, optionally URL-encoded.
    :return: The code, lower-cased.
    :raises NoCodeFound: If the text holds no login code.
    """
    decoded = unquote(text)
    matches = _CODE_IN_URL.findall(decoded)
    if matches:
        return matches[-1].lower()
    bare = decoded.strip().strip("\"'").strip()
    if _BARE_UUID.match(bare):
        return bare.lower()
    raise NoCodeFound
