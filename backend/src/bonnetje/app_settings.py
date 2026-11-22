"""Settings that admins can save on the Admin page, and the settings in force.

The settings in EDITABLE can be set through the environment (or .env) and saved on the Admin
page. A value set through the environment wins and locks the setting, even when it equals
the default; otherwise the saved value applies; otherwise the built-in default. The lock set
is read from the settings built from the environment, never from merged settings, because
copying settings with new values marks those fields as set.

Saved local accounts "off" applies only while OIDC is enabled, so nobody is locked out when
the OIDC settings are removed later.

The api and the worker cache the saved values for REFRESH_SECONDS, so a change applies
within about a minute without a restart.
"""

import logging
import time
from collections.abc import Callable, Mapping
from typing import cast

from annotated_types import Ge, Le
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bonnetje.config import Settings
from bonnetje.db.engine import system_session
from bonnetje.db.models import InstanceSetting

EDITABLE: tuple[str, ...] = (
    "sync_hour",
    "notifications_enabled",
    "notifications_allow_private",
    "notifications_max_targets",
    "catalogue_enabled",
    "catalogue_interval_days",
    "catalogue_requests_per_day",
    "similar_requests_per_day",
    "assortment_requests_per_day",
    "session_days",
    "auth_local",
)
REFRESH_SECONDS = 60

log = logging.getLogger("bonnetje.app_settings")


def env_name(name: str) -> str:
    """Return the env variable of a setting.

    :param name: The setting's name, such as sync_hour.
    :return: The variable's name, such as BONNETJE_SYNC_HOUR.
    """
    return f"BONNETJE_{name.upper()}"


def locked_names(base: Settings) -> frozenset[str]:
    """Return the editable settings that the environment or .env sets.

    :param base: The settings built from the environment.
    :return: The names of the locked settings.
    """
    return frozenset(base.model_fields_set & set(EDITABLE))


def limits(name: str) -> tuple[int | None, int | None]:
    """Return the range of a setting.

    :param name: The setting's name.
    :return: The lowest and highest allowed value; None where there is no limit, and both
        None for a boolean.
    """
    low: int | None = None
    high: int | None = None
    for rule in Settings.model_fields[name].metadata:
        if isinstance(rule, Ge):
            low = cast(int, rule.ge)
        elif isinstance(rule, Le):
            high = cast(int, rule.le)
    return low, high


def effective(base: Settings, saved: Mapping[str, bool | int]) -> Settings:
    """Return the settings in force: the environment's, with the saved values that apply.

    :param base: The settings built from the environment.
    :param saved: The values saved on the Admin page.
    :return: A copy of base with the saved values of the settings that are not locked; a
        saved auth_local of False is left out while OIDC is not enabled. base itself when
        no saved value applies.
    """
    locked = locked_names(base)
    update = {name: saved[name] for name in EDITABLE if name in saved and name not in locked}
    if update.get("auth_local") is False and not base.oidc_enabled:
        del update["auth_local"]
    return base.model_copy(update=update) if update else base


async def read_saved(session: AsyncSession) -> dict[str, bool | int]:
    """Read the values saved on the Admin page.

    :param session: A database session.
    :return: The saved values by name; settings that are not saved are left out.
    """
    columns = [getattr(InstanceSetting, name) for name in EDITABLE]
    row = (await session.execute(select(*columns))).one()
    return {name: value for name, value in zip(EDITABLE, row, strict=True) if value is not None}


async def load_saved() -> dict[str, bool | int]:
    """Read the values saved on the Admin page in a session of its own.

    :return: The saved values by name; settings that are not saved are left out.
    """
    async with system_session() as session:
        return await read_saved(session)


class SavedSettings:
    """The saved values, read again at most every ttl seconds.

    :param ttl: How many seconds the values read stay in use.
    :param clock: Returns the current time in seconds.
    """

    def __init__(
        self, ttl: float = REFRESH_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ttl = ttl
        self._clock = clock
        self._values: dict[str, bool | int] = {}
        self._read_at: float | None = None

    async def values(self) -> dict[str, bool | int]:
        """Return the saved values, read again when they were never read or are too old.

        When the read fails, a warning is logged and the last values read stay in use (none
        when nothing was read yet); the next call tries again.

        :return: The saved values by name.
        """
        now = self._clock()
        if self._read_at is None or now - self._read_at > self._ttl:
            try:
                self._values = await load_saved()
            except Exception as exc:
                log.warning("could not read the saved settings, keeping the last ones: %r", exc)
            else:
                self._read_at = now
        return self._values

    def forget(self) -> None:
        """Make the next call of values read the saved values again."""
        self._read_at = None
