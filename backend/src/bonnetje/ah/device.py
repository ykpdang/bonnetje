"""The phone each linked AH account presents itself as.

An account is linked as either an iPhone or an Android phone, and the Albert Heijn app on
each platform has its own client id. AH binds login codes and tokens to that client id, so
an account keeps its platform until it is linked again.

An account gets one device profile of its platform when it is linked and keeps it for every
request. The app version is not part of the profile: it is the global setting
ah_client_version for iPhones and ah_android_client_version for Android phones, so every
account follows the same app release.
"""

import random
import uuid
from dataclasses import dataclass
from typing import Literal, cast, get_args

Platform = Literal["ios", "android"]

# The client id the Albert Heijn app sends on each platform, in the login URL, the token
# requests and the x-client-name header.
CLIENT_IDS: dict[Platform, str] = {"ios": "appie-ios", "android": "appie-android"}

# Hardware identifier mapped to the iOS versions that model plausibly runs. Keep this list
# small and realistic. To update it, add the identifiers of newly released iPhones, drop
# models that can no longer run the iOS versions the Albert Heijn app supports, and replace
# the iOS versions with releases the models still receive, written as "major.minor".
IOS_DEVICES: dict[str, tuple[str, ...]] = {
    "iPhone14,5": ("18.7", "26.1", "26.2"),  # iPhone 13
    "iPhone14,7": ("18.7", "26.1", "26.2"),  # iPhone 14
    "iPhone15,2": ("18.7", "26.1", "26.2", "26.3"),  # iPhone 14 Pro
    "iPhone15,4": ("18.7", "26.1", "26.2", "26.3"),  # iPhone 15
    "iPhone16,1": ("18.7", "26.1", "26.2", "26.3"),  # iPhone 15 Pro
    "iPhone16,2": ("18.7", "26.1", "26.2", "26.3"),  # iPhone 15 Pro Max
    "iPhone17,1": ("26.1", "26.2", "26.3"),  # iPhone 16 Pro
    "iPhone17,3": ("26.1", "26.2", "26.3"),  # iPhone 16
    "iPhone17,5": ("26.1", "26.2", "26.3"),  # iPhone 16e
    "iPhone18,3": ("26.1", "26.2", "26.3"),  # iPhone 17
}

# Manufacturer and model as the Android app writes them in its user agent (the phone's
# Build.MANUFACTURER and Build.MODEL, so Samsung is lower case and uses its model number),
# mapped to the Android versions that phone plausibly runs. Keep this list small and
# realistic. To update it, add popular phones sold in the Netherlands, drop phones that no
# longer get updates, and list only Android versions that have an entry in
# ANDROID_API_LEVELS.
ANDROID_DEVICES: dict[str, tuple[str, ...]] = {
    "Google Pixel 8": ("15", "16"),
    "Google Pixel 8a": ("15", "16"),
    "Google Pixel 9": ("15", "16"),
    "Google Pixel 9 Pro": ("15", "16"),
    "Google Pixel 10": ("16",),
    "samsung SM-S921B": ("14", "15", "16"),  # Galaxy S24
    "samsung SM-S931B": ("15", "16"),  # Galaxy S25
    "samsung SM-S936B": ("15", "16"),  # Galaxy S25+
    "samsung SM-A556B": ("14", "15", "16"),  # Galaxy A55
    "samsung SM-A566B": ("15", "16"),  # Galaxy A56
    "OnePlus CPH2581": ("15", "16"),  # OnePlus 12
}

# Android version mapped to its API level, which the user agent carries next to the version.
# Stored accounts keep the version they were given, so entries are only ever added.
ANDROID_API_LEVELS: dict[str, int] = {"14": 34, "15": 35, "16": 36}

_DEVICES: dict[Platform, dict[str, tuple[str, ...]]] = {
    "ios": IOS_DEVICES,
    "android": ANDROID_DEVICES,
}


def to_platform(value: str) -> Platform:
    """Check that a stored or requested value is a known platform.

    :param value: The value, like ios.
    :return: The value as a platform.
    :raises ValueError: If it is not ios or android.
    """
    if value not in get_args(Platform):
        raise ValueError(f"unknown platform {value!r}")
    return cast(Platform, value)


@dataclass(frozen=True)
class DeviceProfile:
    """A phone model and its OS version, like iPhone16,1 on iOS 26.1.

    For an iPhone, model is the hardware identifier and os_version is "major.minor". For an
    Android phone, model is the manufacturer and model, like "Google Pixel 9", and os_version
    is the Android version, like 16. installation_id identifies the app installation, the way
    the Android app does in x-fraud-detection-installation-id; it stays the same for as long
    as the account is linked, and is None for a profile that has none yet.
    """

    model: str
    os_version: str
    platform: Platform = "ios"
    installation_id: str | None = None

    @property
    def client_id(self) -> str:
        """The client id of the Albert Heijn app on this profile's platform."""
        return CLIENT_IDS[self.platform]

    def user_agent(self, app_version: str) -> str:
        """Build the user agent the Albert Heijn app sends on this phone.

        :param app_version: The app version, like 9.28.
        :return: The user agent string.
        """
        if self.platform == "android":
            android = f"Android {self.os_version}-API{ANDROID_API_LEVELS[self.os_version]}"
            return f"Appie/{app_version} ({android}; Android; {self.model})"
        ios = self.os_version.replace(".", "_")
        return f"Appie/{app_version} ({self.model}; iPhone; CPU OS {ios} like Mac OS X)"


def pick_device_profile(
    platform: Platform = "ios", rng: random.Random | None = None
) -> DeviceProfile:
    """Pick a random listed phone of a platform and one of the OS versions listed for it.

    :param platform: The platform to pick a phone of.
    :param rng: Source of randomness; defaults to the random module's shared generator.
    :return: The profile, with a new installation id.
    """
    chooser = rng or random
    devices = _DEVICES[platform]
    model = chooser.choice(list(devices))
    installation_id = str(uuid.UUID(int=chooser.getrandbits(128), version=4))
    return DeviceProfile(model, chooser.choice(devices[model]), platform, installation_id)
