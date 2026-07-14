"""Discover Chrome profiles and clone them so automation never touches the originals."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from .chrome_paths import chrome_root

CHROME_ROOT = chrome_root()

# Only the session-bearing files. Copying a whole profile means ~80MB each; this is ~1MB.
PROFILE_FILES = [
    "Cookies",
    "Cookies-journal",
    "Preferences",
    "Secure Preferences",
    "Login Data",
    "Web Data",
]
PROFILE_DIRS = [
    "Local Storage",
    "Session Storage",
    "IndexedDB",
    "Network",
]


@dataclass
class ChromeProfile:
    dir_name: str  # e.g. "Profile 18"
    name: str  # display name shown in Chrome
    email: str

    @property
    def path(self) -> Path:
        return CHROME_ROOT / self.dir_name

    @property
    def slug(self) -> str:
        keep = [c if c.isalnum() else "_" for c in self.name]
        return "".join(keep).strip("_")[:40] or self.dir_name.replace(" ", "_")


def list_profiles() -> list[ChromeProfile]:
    local_state = json.loads((CHROME_ROOT / "Local State").read_text())
    cache = local_state["profile"]["info_cache"]
    profiles = [
        ChromeProfile(dir_name=key, name=info.get("name", key), email=info.get("user_name", ""))
        for key, info in cache.items()
        if (CHROME_ROOT / key).is_dir()
    ]
    return sorted(profiles, key=lambda p: p.dir_name)


def get_profile(dir_name: str) -> ChromeProfile:
    for profile in list_profiles():
        if profile.dir_name == dir_name:
            return profile
    raise KeyError(f"Khong tim thay Chrome profile: {dir_name!r}")


def clone_profile(profile: ChromeProfile, workdir: Path) -> Path:
    """Build a throwaway user-data-dir holding a copy of `profile` as its Default profile.

    Chrome locks a profile while it is open, and we do not want automation writing to the
    real one. The clone keeps the original untouched and lets the user keep browsing.
    """
    user_data_dir = workdir / profile.dir_name.replace(" ", "_")
    if user_data_dir.exists():
        shutil.rmtree(user_data_dir)
    default = user_data_dir / "Default"
    default.mkdir(parents=True)

    # The cookie encryption key lives in Local State, keyed to the macOS Keychain.
    shutil.copy2(CHROME_ROOT / "Local State", user_data_dir / "Local State")

    for name in PROFILE_FILES:
        src = profile.path / name
        if src.is_file():
            shutil.copy2(src, default / name)
    for name in PROFILE_DIRS:
        src = profile.path / name
        if src.is_dir():
            shutil.copytree(src, default / name, dirs_exist_ok=True)

    return user_data_dir
