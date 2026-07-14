"""All user-tunable config in one place: run pacing, Telegram notifications, Google Drive
upload, and the auto-run schedule. Persisted to settings.json.

Run-pacing defaults are the safe ones (1 profile at a time, a real gap between them). Everything
else is off until the user fills it in.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path

SETTINGS_FILE = Path(__file__).resolve().parent.parent / "settings.json"

MAX_CONCURRENCY = 8  # a hard ceiling; more than this from one IP is asking for trouble


@dataclass
class Settings:
    # --- run pacing ---
    concurrency: int = 1
    gap_min: float = 25.0
    gap_max: float = 75.0

    # --- Telegram notifications ---
    telegram_enabled: bool = False
    telegram_token: str = ""
    telegram_chat_id: str = ""
    notify_on_error: bool = True  # ping when a session fails / captcha / download error
    notify_on_upload: bool = True  # ping when a batch is uploaded to Drive (with the link)

    # --- Google Drive upload ---
    drive_enabled: bool = False

    # --- auto-run schedule ---
    schedule_enabled: bool = False
    schedule_time: str = "07:00"  # local HH:MM
    schedule_days: int = 1  # report window = last N days

    def sanitized(self) -> "Settings":
        s = Settings(**asdict(self))
        s.concurrency = max(1, min(MAX_CONCURRENCY, int(s.concurrency)))
        lo, hi = max(0.0, float(s.gap_min)), max(0.0, float(s.gap_max))
        s.gap_min, s.gap_max = (min(lo, hi), max(lo, hi))
        s.gap_min, s.gap_max = round(s.gap_min, 1), round(s.gap_max, 1)
        s.schedule_days = max(1, min(365, int(s.schedule_days)))
        if not re.match(r"^\d{1,2}:\d{1,2}$", str(s.schedule_time)):
            s.schedule_time = "07:00"
        else:
            h, m = (int(x) for x in s.schedule_time.split(":"))
            s.schedule_time = f"{min(23, h):02d}:{min(59, m):02d}"
        s.telegram_token = str(s.telegram_token).strip()
        s.telegram_chat_id = str(s.telegram_chat_id).strip()
        return s


_FIELDS = {f.name for f in fields(Settings)}


def load_settings() -> Settings:
    if SETTINGS_FILE.is_file():
        try:
            data = json.loads(SETTINGS_FILE.read_text())
            return Settings(**{k: v for k, v in data.items() if k in _FIELDS}).sanitized()
        except Exception:
            pass
    return Settings()


def save_settings(**updates) -> Settings:
    """Merge `updates` into the current settings and persist. Unknown keys are ignored."""
    current = asdict(load_settings())
    for k, v in updates.items():
        if k in _FIELDS and v is not None:
            current[k] = v
    s = Settings(**current).sanitized()
    SETTINGS_FILE.write_text(json.dumps(asdict(s), indent=2, ensure_ascii=False))
    return s
