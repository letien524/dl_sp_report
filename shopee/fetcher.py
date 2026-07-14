"""Fetch reports the safe way: from inside a real Chrome tab on the real report page.

Why this and not `requests`: a same-origin `fetch()` executed in the logged-in report page
goes out through Chrome's own network stack. Its TLS fingerprint (JA3/JA4), HTTP/2 framing,
header order, and cookie handling are byte-for-byte identical to the web app's own calls —
because it *is* the web app's Chrome making the call. Measured difference vs `requests`:
requests speaks HTTP/1.1 with an OpenSSL JA3; Chrome speaks h2 with a completely different
JA3. Shopee can see that difference; it cannot see this one.

Each account runs in its OWN profile so the device fingerprint stays tied to that account:
 - chrome-profile sessions  -> a fresh clone of the user's real Chrome profile (mirrors device)
 - imported / manual login   -> a persistent per-account dir kept under browser_state/

When Shopee shows a captcha / verification, automation pauses and waits for a human to clear it
in the (visible) Chrome window, then continues.
"""

from __future__ import annotations

import json
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

from . import humanize
from .api import NeedsHuman, ReportWindow, SessionExpired
from .profiles import clone_profile, get_profile
from .session import AUTH_COOKIES as AUTH_COOKIE_NAMES
from .session import SHOPEE_DOMAIN, Session

REPORT_URL = "https://affiliate.shopee.co.id/report/conversion_report"
REPORT_ENDPOINT = "/api/v3/report/list"
LOGIN_HOST = "shopee.co.id/buyer/login"
PAGE_SIZE = 100

# The report page renders this Ant Design date-range input only once the authenticated report
# view has loaded. Its presence is our "we're really on the report, not a captcha/login" signal.
READY_SELECTOR = ".ant-calendar-range-picker-input"
READY_TIMEOUT_MS = 12_000
CAPTCHA_WAIT_MS = 300_000  # how long to wait for a human to clear a captcha before giving up

BROWSER_STATE = Path(__file__).resolve().parent.parent / "browser_state"
IGNORE_ARGS = ["--use-mock-keychain"]  # see browser.py — without this, cookies decrypt to garbage
LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled", "--no-first-run", "--no-default-browser-check"]

# The one header the app adds that Chrome won't add on its own. Everything else (cookie, referer,
# sec-fetch-*, user-agent, accept) Chrome fills in natively, exactly as for the app's own requests.
IN_PAGE_FETCH = """
async ({url, programType}) => {
  const r = await fetch(url, {
    method: 'GET',
    credentials: 'include',
    headers: {'affiliate-program-type': String(programType), 'accept': 'application/json, text/plain, */*'},
  });
  const text = await r.text();
  return {status: r.status, text};
}
"""


@contextmanager
def _context(session: Session):
    """Open a real Chrome context for this account, in its own profile."""
    tmp = None
    inject = True
    if session.source == "chrome-profile" and session.note:
        # note holds the source Chrome dir name, e.g. "Profile 18". Clone it fresh each run so the
        # working copy mirrors the real device (same localStorage, same fingerprint) and the real
        # profile is never opened by automation. The clone is already logged in, so no injection.
        tmp = tempfile.TemporaryDirectory()
        try:
            user_data_dir = clone_profile(get_profile(session.note), Path(tmp.name))
            inject = False
        except KeyError:
            tmp.cleanup()
            tmp = None
            user_data_dir = _persistent_dir(session)
    else:
        user_data_dir = _persistent_dir(session)

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            channel="chrome",
            headless=False,  # Shopee blocks headless; headed also lets the user solve captchas
            viewport={"width": 1440, "height": 900},
            args=LAUNCH_ARGS,
            ignore_default_args=IGNORE_ARGS,
        )
        try:
            if inject:
                _inject_cookies(ctx, session)
            yield ctx
        finally:
            ctx.close()
            if tmp:
                tmp.cleanup()


def _persistent_dir(session: Session) -> Path:
    """Stable working dir per account, so device fingerprint stays consistent across runs."""
    d = BROWSER_STATE / session.slug
    d.mkdir(parents=True, exist_ok=True)
    return d


def _inject_cookies(ctx, session: Session) -> None:
    cookies = []
    for c in session.cookies:
        cookie = {k: c[k] for k in ("name", "value") if k in c}
        cookie["domain"] = c.get("domain") or f".{SHOPEE_DOMAIN}"
        cookie["path"] = c.get("path") or "/"
        if c.get("expires", -1) and c["expires"] > 0:
            cookie["expires"] = c["expires"]
        cookie["httpOnly"] = bool(c.get("httpOnly", False))
        cookie["secure"] = bool(c.get("secure", True))
        ss = c.get("sameSite", "Lax")
        cookie["sameSite"] = ss if ss in ("Strict", "Lax", "None") else "Lax"
        cookies.append(cookie)
    if cookies:
        ctx.add_cookies(cookies)


# --- readiness / captcha handling -----------------------------------------------------------


def _report_ready(page, timeout: int = READY_TIMEOUT_MS) -> bool:
    try:
        page.wait_for_selector(READY_SELECTOR, timeout=timeout)
        return True
    except Exception:
        return False


def _handle_captcha(page, who: str, log, on_captcha, should_stop) -> bool:
    """A captcha is on screen. If we have an on_captcha hook (interactive UI), bring the window
    forward and wait for the user to solve it and click Continue, then confirm the report loaded.
    Returns True if cleared, False to give up (skip the account). No hook => always False (skip).
    """
    if on_captcha is None:
        return False
    try:
        page.bring_to_front()
    except Exception:
        pass
    for _ in range(6):  # allow a few Continue attempts if solved too early
        if should_stop():
            return False
        resumed = on_captcha(who, page)  # blocks until the user clicks "Tiếp tục" (or stop/timeout)
        if not resumed:
            return False
        if _report_ready(page, timeout=8000):
            log(f"  {who}: da qua captcha, tiep tuc tai.")
            return True
        log(f"  {who}: van chua qua captcha, cho giai tiep roi bam Tiep tuc.")
    return False


def _open_report_page(ctx, who: str, log, on_captcha=None, should_stop=lambda: False):
    """Land on the report page. On captcha, wait for the user (if interactive) or raise to skip."""
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(REPORT_URL, wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_timeout(1500)
    if LOGIN_HOST in page.url:
        raise SessionExpired("Bi chuyen ve trang login — session het han")
    if not _report_ready(page, timeout=READY_TIMEOUT_MS):
        if LOGIN_HOST in page.url:
            raise SessionExpired("Bi chuyen ve trang login — session het han")
        if not _handle_captcha(page, who, log, on_captcha, should_stop):
            raise NeedsHuman("Gap CAPTCHA/xac minh cua Shopee — can fix tay")
    humanize.read_pause()
    humanize.wiggle(page)
    return page


def _api_get(page, path: str, params: dict) -> dict:
    """Same-origin fetch from inside the report page. Native Chrome request."""
    url = f"https://affiliate.shopee.co.id{path}?{urlencode(params)}"
    res = page.evaluate(IN_PAGE_FETCH, {"url": url, "programType": 1})
    status, text = res["status"], res["text"]
    if status in (401, 403):
        raise SessionExpired(f"HTTP {status}")
    if status == 429:
        raise RuntimeError("HTTP 429 — Shopee dang gioi han tan suat, dung lai")
    if status >= 400:
        raise RuntimeError(f"HTTP {status}")
    try:
        body = json.loads(text)
    except ValueError:
        # HTML instead of JSON: either the login page (expired) or a captcha/verify interstitial.
        if LOGIN_HOST in page.url:
            raise SessionExpired("Nhan duoc HTML trang login")
        raise NeedsHuman("Nhan duoc HTML thay vi JSON — co the la trang captcha/xac minh")
    if body.get("code") not in (0, None):
        msg = str(body.get("msg", ""))
        low = msg.lower()
        if any(k in low for k in ("captcha", "verify", "verif")):
            raise NeedsHuman(f"API yeu cau xac minh: {msg}")
        if any(k in low for k in ("login", "auth", "unauthor")):
            raise SessionExpired(msg)
        raise RuntimeError(f"API code={body.get('code')} msg={msg}")
    return body.get("data") or {}


# --- public API -----------------------------------------------------------------------------


def verify(session: Session) -> dict:
    """Quick health check via a real Chrome tab. Does not long-wait on captchas."""
    with _context(session) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(REPORT_URL, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(1500)
        if LOGIN_HOST in page.url:
            return {"alive": False, "detail": "Session het han — dung 'Refresh session'"}
        if not _report_ready(page, timeout=READY_TIMEOUT_MS):
            return {"alive": False, "detail": "Gap captcha/xac minh — dung 'Mo profile that' roi 'Refresh session'"}
        try:
            me = _api_get(page, "/api/v3/user/profile", {})
        except SessionExpired as exc:
            return {"alive": False, "detail": str(exc)}
        except NeedsHuman:
            return {"alive": False, "detail": "Gap captcha/xac minh — dung 'Mo profile that' roi 'Refresh session'"}
        name = me.get("username") or me.get("nickname") or me.get("user_name") or "?"
        return {"alive": True, "detail": f"OK — tai khoan Shopee: {name}"}


def fetch_report(
    session: Session, window: ReportWindow, log=lambda s: None, should_stop=lambda: False, on_captcha=None
) -> list[dict]:
    """Pull the whole conversion report for `window`, paging through with human pacing.

    If `on_captcha` is given (interactive UI), a captcha pauses this account until the user solves
    it and resumes; without it, a captcha raises to skip the account. `should_stop()` is checked
    between pages so a cancel takes effect quickly; whatever was fetched so far is returned.
    """
    who = session.account
    start, end = window.epochs()
    rows: list[dict] = []
    with _context(session) as ctx:
        page = _open_report_page(ctx, who, log, on_captcha, should_stop)
        page_num = 1
        while True:
            if should_stop():
                log(f"  {who}: da dung, tra ve {len(rows)} dong da lay.")
                break
            try:
                data = _paged(page, start, end, page_num)
            except NeedsHuman:
                if not _handle_captcha(page, who, log, on_captcha, should_stop):
                    raise
                continue  # retry the same page after the user resumes
            batch = data.get("list") or []
            rows.extend(batch)
            total = int(data.get("total_count") or 0)
            log(f"    trang {page_num}: +{len(batch)} (tong {len(rows)}/{total})")
            if len(batch) < PAGE_SIZE or len(rows) >= total or not batch:
                break
            page_num += 1
            humanize.between_pages()
            humanize.wiggle(page)
    return rows


def _paged(page, start, end, page_num) -> dict:
    return _api_get(
        page,
        REPORT_ENDPOINT,
        {
            "page_size": PAGE_SIZE,
            "page_num": page_num,
            "purchase_time_s": start,
            "purchase_time_e": end,
            "version": 1,
        },
    )


def refresh_session(session: Session, log=lambda s: None, wait_ms: int = CAPTCHA_WAIT_MS) -> list[dict]:
    """Re-capture the newest cookies for an account. Returns a fresh Playwright cookie list.

    - chrome-profile source: re-read from the REAL Chrome profile (clone it, grab session). The
      expected flow is: user clicks "Mo profile that", fixes login/captcha in their real Chrome,
      then clicks Refresh — this reads that fixed state back.
    - import / manual source: open the account's own browser window and wait for the user to log
      in / clear the captcha there, then capture the cookies.
    """
    if session.source == "chrome-profile" and session.note:
        from .browser import grab_session_from_profile

        try:
            profile = get_profile(session.note)
        except KeyError:
            profile = None
        if profile is not None:
            log(f"Doc lai session tu profile that: {profile.dir_name}")
            state = grab_session_from_profile(profile)
            auth = [c for c in (state or {}).get("cookies", []) if c.get("name") in AUTH_COOKIE_NAMES]
            if not state or not auth:
                raise SessionExpired(
                    "Profile that chua dang nhap. Bam 'Mo profile that', dang nhap / giai captcha, "
                    "roi bam 'Refresh session' lai."
                )
            return state["cookies"]

    # No real local profile: open this account's own window and let the user fix it live.
    _persistent_dir(session)  # ensure the persistent dir exists so _context uses it
    holder: list = []
    with _context(session) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(REPORT_URL, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(1500)
        try:
            page.bring_to_front()
        except Exception:
            pass
        log("Hay dang nhap / giai captcha trong cua so Chrome vua mo. Dang cho...")
        deadline = time.time() + wait_ms / 1000
        while time.time() < deadline:
            if _report_ready(page, timeout=3000):
                log("Da dang nhap, dang luu session moi.")
                break
            time.sleep(2)
        else:
            raise SessionExpired("Het thoi gian cho dang nhap / xac minh")
        holder.append(ctx.cookies())
    return holder[0]
