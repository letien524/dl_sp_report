"""OS-specific Chrome locations, so the same code runs on macOS and Windows (and Linux)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform.startswith("win")


def chrome_root() -> Path:
    """The Chrome 'User Data' directory that holds all profiles + Local State."""
    if IS_MAC:
        return Path.home() / "Library/Application Support/Google/Chrome"
    if IS_WIN:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
        return Path(base) / "Google/Chrome/User Data"
    return Path.home() / ".config/google-chrome"  # Linux


def chrome_binary() -> str:
    """Path to the Chrome executable (used to open a real profile for manual fixes)."""
    if IS_MAC:
        return "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if IS_WIN:
        candidates = [
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]
        for c in candidates:
            if os.path.isfile(c):
                return c
        return candidates[0]
    for c in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium"):
        if os.path.isfile(c):
            return c
    return "google-chrome"
