"""Session store: one saved Shopee login per account, in Playwright storage_state format.

Sessions are the unit the tool works with, deliberately decoupled from Chrome profiles. A
session can come from a local Chrome profile, from a hand login, or pasted in from another
machine — once stored, the daily download does not need a browser at all.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SESSION_DIR = Path(__file__).resolve().parent.parent / "sessions"
SHOPEE_DOMAIN = "shopee.co.id"
# Shopee's login tokens. If these are absent the session is not a logged-in one.
AUTH_COOKIES = {"SPC_EC", "SPC_ST", "SPC_R_T_ID", "SPC_U"}


@dataclass
class Session:
    account: str  # human label, e.g. "1v - phughsv51"
    cookies: list[dict[str, Any]]
    source: str = "unknown"  # chrome-profile | manual-login | import
    imported_at: float = 0.0
    note: str = ""

    @property
    def slug(self) -> str:
        return re.sub(r"[^a-zA-Z0-9]+", "_", self.account).strip("_").lower() or "account"

    @property
    def path(self) -> Path:
        return SESSION_DIR / f"{self.slug}.json"

    @property
    def auth_cookies(self) -> list[dict]:
        return [c for c in self.cookies if c.get("name") in AUTH_COOKIES]

    def expires_at(self) -> float | None:
        """Earliest expiry among the auth cookies — when the session stops working."""
        stamps = [c["expires"] for c in self.auth_cookies if c.get("expires", -1) > 0]
        return min(stamps) if stamps else None

    def is_expired(self) -> bool:
        exp = self.expires_at()
        return exp is not None and exp <= time.time()

    def looks_valid(self) -> bool:
        """Cheap local check. Only a real API call proves a session works."""
        return bool(self.auth_cookies) and not self.is_expired()

    def cookie_header(self) -> str:
        relevant = [c for c in self.cookies if SHOPEE_DOMAIN in (c.get("domain") or "")]
        return "; ".join(f"{c['name']}={c['value']}" for c in relevant)

    def save(self) -> Path:
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False))
        return self.path

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)

    @classmethod
    def load(cls, slug: str) -> "Session":
        data = json.loads((SESSION_DIR / f"{slug}.json").read_text())
        return cls(**data)


def list_sessions() -> list[Session]:
    if not SESSION_DIR.is_dir():
        return []
    out = []
    for f in sorted(SESSION_DIR.glob("*.json")):
        try:
            out.append(Session(**json.loads(f.read_text())))
        except Exception:
            continue
    return out


def save_session(account: str, cookies: list[dict], source: str, note: str = "") -> Session:
    session = Session(
        account=account,
        cookies=_normalise(cookies),
        source=source,
        imported_at=time.time(),
        note=note,
    )
    session.save()
    return session


# --- Import: accept whatever format the user happens to have -------------------------------


def parse_cookies(raw: str) -> list[dict]:
    """Turn a pasted blob into a cookie list. Auto-detects the four formats people actually have.

    1. Playwright storage_state    {"cookies": [...]}
    2. Cookie-Editor / EditThisCookie export   [{name, value, domain, expirationDate...}]
    3. Netscape cookies.txt        domain \t flag \t path \t secure \t expiry \t name \t value
    4. Raw Cookie header           SPC_EC=abc; SPC_ST=def
    """
    raw = raw.strip()
    if not raw:
        raise ValueError("Chua dan noi dung session nao.")

    if raw.startswith("{") or raw.startswith("["):
        data = json.loads(raw)
        if isinstance(data, dict):
            cookies = data.get("cookies")
            if not isinstance(cookies, list):
                raise ValueError("JSON khong co truong 'cookies'.")
        else:
            cookies = data
        return _normalise(cookies)

    if "\t" in raw or raw.lstrip().startswith("# Netscape"):
        cookies = []
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            domain, _flag, path, secure, expiry, name, value = parts[:7]
            cookies.append(
                {
                    "name": name,
                    "value": value,
                    "domain": domain,
                    "path": path or "/",
                    "expires": float(expiry or -1),
                    "secure": secure.upper() == "TRUE",
                }
            )
        if cookies:
            return _normalise(cookies)

    if "=" in raw:
        cookies = []
        for part in raw.replace("\n", ";").split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            name, _, value = part.partition("=")
            cookies.append(
                {
                    "name": name.strip(),
                    "value": value.strip(),
                    "domain": f".{SHOPEE_DOMAIN}",
                    "path": "/",
                    "expires": -1,
                }
            )
        if cookies:
            return _normalise(cookies)

    raise ValueError("Khong nhan dang duoc dinh dang session.")


def _normalise(cookies: list[dict]) -> list[dict]:
    """Coerce the various export shapes into Playwright's cookie schema."""
    out = []
    for c in cookies:
        name = c.get("name")
        if not name or "value" not in c:
            continue
        expires = c.get("expires", c.get("expirationDate", -1))
        try:
            expires = float(expires)
        except (TypeError, ValueError):
            expires = -1
        same_site = str(c.get("sameSite", "Lax")).capitalize()
        if same_site in ("No_restriction", "Unspecified", "None"):
            same_site = "None"
        elif same_site not in ("Strict", "Lax"):
            same_site = "Lax"
        out.append(
            {
                "name": name,
                "value": str(c["value"]),
                "domain": c.get("domain") or f".{SHOPEE_DOMAIN}",
                "path": c.get("path") or "/",
                "expires": expires,
                "httpOnly": bool(c.get("httpOnly", False)),
                "secure": bool(c.get("secure", True)),
                "sameSite": same_site,
            }
        )
    return out
