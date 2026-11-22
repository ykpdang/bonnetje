"""Shared GraphQL query helpers and the AH login URL."""

from collections.abc import Sequence

from bonnetje.ah.device import CLIENT_IDS, Platform
from bonnetje.config import Settings


def build_aliased_query(field_template: str, ids: Sequence[int], prefix: str) -> str:
    """Build one query that requests the same field for many ids.

    Each id gets an alias <prefix><index> so the results can be told apart.

    :param field_template: A field selection containing the placeholder {id}.
    :param ids: The ids to substitute into the template.
    :param prefix: The alias prefix.
    :return: The query text.
    """
    fields = " ".join(
        f"{prefix}{index}: {field_template.replace('{id}', str(item))}"
        for index, item in enumerate(ids)
    )
    return f"query {{ {fields} }}"


def build_convert_query(hq_ids: Sequence[int]) -> str:
    """Build a query converting several HQ product ids to webshop ids.

    :param hq_ids: The HQ product ids.
    :return: The query text, with aliases c0..cN.
    """
    return build_aliased_query("productConvertId(sourceId: {id})", hq_ids, "c")


def login_url(settings: Settings, platform: Platform) -> str:
    """Return the URL where a user logs in to AH to obtain an authorization code.

    :param settings: Application settings.
    :param platform: The platform whose app client id the code is made for.
    :return: The login URL; the Android app's asks for the light theme, as that app does.
    """
    return (
        f"{settings.ah_login_base}/secure/oauth/authorize"
        f"?client_id={CLIENT_IDS[platform]}"
        "&redirect_uri=appie://login-exit&response_type=code"
        + ("&theme=LIGHT" if platform == "android" else "")
    )
