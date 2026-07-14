"""Read Shopee cookies straight from a Chrome profile's on-disk Cookies database, on macOS,
Windows, and Linux.

Why not just use Playwright's `context.cookies()` / `storage_state()`: with `channel="chrome"`
persistent contexts, those calls return an EMPTY list even when the profile is clearly logged
in (the cookies show up in `document.cookie` and authenticate requests fine). That is a known
CDP quirk. Reading the SQLite directly is reliable.

The cookie NAME, DOMAIN and EXPIRY are plaintext columns, so we can always report which login
tokens exist and when they expire. The VALUE is encrypted; decryption is OS-specific:
  - macOS:   AES-128-CBC, key = PBKDF2(Keychain "Chrome Safe Storage" password, 'saltysalt').
  - Windows: AES-256-GCM (v10) with a key stored (DPAPI-wrapped) in the profile's Local State;
             older cookies are raw DPAPI blobs. Chrome 127+ App-Bound (v20) is NOT supported and
             yields an empty value.
If decryption is unavailable, the value is empty — for chrome-profile sessions that is fine, since
fetching re-clones the real profile and uses Chrome's own cookie store.
"""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .chrome_paths import IS_MAC, IS_WIN

SAMESITE = {-1: "Lax", 0: "None", 1: "Lax", 2: "Strict"}
COOKIE_LOCATIONS = ["Default/Network/Cookies", "Default/Cookies", "Network/Cookies", "Cookies"]


# --- key retrieval --------------------------------------------------------------------------


def _mac_key() -> bytes | None:
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-w", "-s", "Chrome Safe Storage", "-a", "Chrome"],
            capture_output=True,
            timeout=10,
        )
        if out.returncode != 0 or not out.stdout:
            return None
        password = out.stdout.strip()
    except Exception:
        return None
    return hashlib.pbkdf2_hmac("sha1", password, b"saltysalt", 1003, dklen=16)


def _win_dpapi_unprotect(data: bytes) -> bytes | None:
    """Call Windows CryptUnprotectData via ctypes (no extra dependency)."""
    try:
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = BLOB()
        if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        ):
            return None
        out = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)
        return out
    except Exception:
        return None


def _win_key(local_state: Path | None) -> bytes | None:
    if not local_state or not Path(local_state).is_file():
        return None
    try:
        data = json.loads(Path(local_state).read_text(encoding="utf-8"))
        enc_key = base64.b64decode(data["os_crypt"]["encrypted_key"])
        return _win_dpapi_unprotect(enc_key[5:])  # strip the "DPAPI" prefix
    except Exception:
        return None


def _get_key(local_state: Path | None) -> bytes | None:
    if IS_MAC:
        return _mac_key()
    if IS_WIN:
        return _win_key(local_state)
    return None


# --- decryption -----------------------------------------------------------------------------


def _mac_decrypt(encrypted: bytes, key: bytes) -> str | None:
    if encrypted[:3] not in (b"v10", b"v11"):
        return None
    try:
        dec = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
        raw = dec.update(encrypted[3:]) + dec.finalize()
        raw = raw[: -raw[-1]] if raw else raw  # strip PKCS7 padding
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw[32:].decode("utf-8", "replace")  # newer Chrome prepends 32-byte domain hash
    except Exception:
        return None


def _win_decrypt(encrypted: bytes, key: bytes | None) -> str | None:
    prefix = encrypted[:3]
    if prefix in (b"v10", b"v11"):
        if key is None:
            return None
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            nonce, payload = encrypted[3:15], encrypted[15:]
            plain = AESGCM(key).decrypt(nonce, payload, None)
            # Chrome may prepend a 32-byte SHA256(domain) to the plaintext.
            try:
                return plain.decode("utf-8")
            except UnicodeDecodeError:
                return plain[32:].decode("utf-8", "replace")
        except Exception:
            return None
    if prefix == b"v20":
        return None  # App-Bound Encryption — not supported; value stays empty
    # Pre-v10: the whole value is a raw DPAPI blob.
    out = _win_dpapi_unprotect(encrypted)
    return out.decode("utf-8", "replace") if out else None


def _decrypt(encrypted: bytes, key: bytes | None) -> str | None:
    if not encrypted:
        return None
    if IS_WIN:
        return _win_decrypt(encrypted, key)
    if key is None:
        return None
    return _mac_decrypt(encrypted, key)


def _expires(expires_utc: int) -> float:
    # Chrome stores microseconds since 1601-01-01. 0 == session cookie.
    if not expires_utc:
        return -1.0
    return expires_utc / 1_000_000 - 11_644_473_600


# --- public API -----------------------------------------------------------------------------


def find_cookies_db(user_data_dir: Path) -> Path | None:
    for rel in COOKIE_LOCATIONS:
        p = Path(user_data_dir) / rel
        if p.is_file():
            return p
    return None


def read_from_dir(user_data_dir: Path) -> list[dict]:
    """Read shopee cookies from whichever Cookies DB a user-data-dir uses (with its Local State)."""
    db = find_cookies_db(user_data_dir)
    if not db:
        return []
    return read_shopee_cookies(db, local_state=Path(user_data_dir) / "Local State")


def read_shopee_cookies(cookies_db: Path, local_state: Path | None = None) -> list[dict]:
    """Return Playwright-format cookie dicts for all shopee domains in this Cookies DB."""
    if not Path(cookies_db).is_file():
        return []
    key = _get_key(local_state)
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "Cookies"
        shutil.copy2(cookies_db, copy)  # Chrome may hold a lock; never touch the original
        con = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT host_key, name, encrypted_value, path, expires_utc, is_secure, "
                "is_httponly, samesite FROM cookies WHERE host_key LIKE '%shopee%'"
            ).fetchall()
        finally:
            con.close()

    cookies = []
    for host, name, enc, path, exp, secure, httponly, samesite in rows:
        value = _decrypt(enc, key)
        cookies.append(
            {
                "name": name,
                "value": value or "",
                "domain": host,
                "path": path or "/",
                "expires": _expires(exp),
                "secure": bool(secure),
                "httpOnly": bool(httponly),
                "sameSite": SAMESITE.get(samesite, "Lax"),
            }
        )
    return cookies
