"""Launching Chrome for the two jobs that genuinely need a browser: importing a session
from a local Chrome profile, and letting the user log in by hand."""

from __future__ import annotations

import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import sync_playwright

from .chrome_cookies import read_from_dir
from .chrome_paths import chrome_binary
from .profiles import ChromeProfile, clone_profile

CHROME_BIN = chrome_binary()

REPORT_URL = "https://affiliate.shopee.co.id/report/conversion_report"
LOGIN_HOST = "shopee.co.id/buyer/login"
# The authenticated report only renders this date-range input once the session is accepted.
# Waiting for it is far more reliable than sleeping a fixed time and checking the URL, which
# races against Shopee's auth bounce (the page can sit on an intermediate URL for a few seconds).
READY_SELECTOR = ".ant-calendar-range-picker-input"

# Playwright's default arg list contains --use-mock-keychain, which makes Chrome derive a dummy
# cookie-encryption key instead of reading the real one from the macOS Keychain. Every existing
# cookie then decrypts to garbage and the profile looks logged out. Shopee also blocks headless,
# so both browser paths below run headed.
IGNORE_ARGS = ["--use-mock-keychain"]
LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled", "--no-first-run"]


@contextmanager
def chrome_context(user_data_dir: Path, headless: bool = False):
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            channel="chrome",
            headless=headless,
            viewport={"width": 1500, "height": 950},
            args=LAUNCH_ARGS,
            ignore_default_args=IGNORE_ARGS,
        )
        try:
            yield ctx
        finally:
            ctx.close()


def _is_logged_in(ctx, timeout_ms: int = 15_000) -> bool:
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(REPORT_URL, wait_until="domcontentloaded", timeout=60_000)
    try:
        # Logged in only if the authenticated report actually renders.
        page.wait_for_selector(READY_SELECTOR, timeout=timeout_ms)
        return True
    except Exception:
        return False


def open_real_profile(profile: ChromeProfile, url: str = REPORT_URL) -> None:
    """Open the user's REAL Chrome profile (not a clone) on the report page.

    This is the manual-fix path: the user logs in / solves a captcha here, and because it is the
    real profile, that fix persists. `refresh_session` then reads the fixed state back. Launching
    the Chrome binary with --profile-directory opens a window in the user's own Chrome instance,
    so it does not fight the profile lock the way automation on the live profile would.
    """
    subprocess.Popen(
        [CHROME_BIN, f"--profile-directory={profile.dir_name}", url],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def grab_session_from_profile(profile: ChromeProfile) -> dict | None:
    """Open a throwaway copy of a real Chrome profile and lift its Shopee session out.

    Returns {"cookies": [...]} in Playwright format, or None if that profile is not logged in.
    Cookies are read straight from the clone's SQLite (not via Playwright, whose cookie export
    is unreliable for real-Chrome persistent contexts). The user's real profile is never opened.

    Retries once: a fresh clone occasionally lands on a transient challenge / slow auth bounce.
    """
    for attempt in range(2):
        with tempfile.TemporaryDirectory() as tmp:
            user_data_dir = clone_profile(profile, Path(tmp))
            with chrome_context(user_data_dir) as ctx:
                logged_in = _is_logged_in(ctx)
            if logged_in:
                # Context closed => cookie DB flushed; read the freshest cookies from disk.
                cookies = read_from_dir(user_data_dir)
                if cookies:
                    return {"cookies": cookies}
    return None


def login_interactively(timeout_ms: int = 300_000) -> dict | None:
    """Open a clean Chrome window and wait for the user to finish logging in themselves.

    This is the escape hatch for accounts whose session has expired, and for accounts that
    live on another machine entirely.
    """
    with tempfile.TemporaryDirectory() as tmp:
        user_data_dir = Path(tmp) / "fresh"
        user_data_dir.mkdir()
        ok = False
        with chrome_context(user_data_dir) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(REPORT_URL, wait_until="domcontentloaded", timeout=60_000)
            try:
                page.wait_for_url(
                    lambda url: LOGIN_HOST not in url and "affiliate.shopee.co.id" in url,
                    timeout=timeout_ms,
                )
                page.wait_for_timeout(4000)
                ok = True
            except Exception:
                ok = False
        if not ok:
            return None
        cookies = read_from_dir(user_data_dir)
        return {"cookies": cookies} if cookies else None
