"""Report window helpers and shared errors.

Note: there is deliberately NO `requests`-based HTTP client here. Requests speaks HTTP/1.1 with
a Python/OpenSSL TLS fingerprint that does not match Chrome, which Shopee can flag. All network
calls go through a real Chrome tab instead — see fetcher.py.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

JAKARTA = dt.timezone(dt.timedelta(hours=7))  # WIB — report windows are day-aligned in local time


class SessionExpired(RuntimeError):
    """The stored cookies no longer authenticate. The account needs a fresh login."""


class NeedsHuman(RuntimeError):
    """Shopee is showing a captcha / verification challenge that only a person can clear."""


@dataclass
class ReportWindow:
    start: dt.date
    end: dt.date

    @classmethod
    def last_n_days(cls, n: int, today: dt.date | None = None) -> "ReportWindow":
        today = today or dt.datetime.now(JAKARTA).date()
        return cls(start=today - dt.timedelta(days=n - 1), end=today)

    @classmethod
    def yesterday(cls, today: dt.date | None = None) -> "ReportWindow":
        today = today or dt.datetime.now(JAKARTA).date()
        day = today - dt.timedelta(days=1)
        return cls(start=day, end=day)

    def epochs(self) -> tuple[int, int]:
        lo = dt.datetime.combine(self.start, dt.time.min, tzinfo=JAKARTA)
        hi = dt.datetime.combine(self.end, dt.time.max, tzinfo=JAKARTA)
        return int(lo.timestamp()), int(hi.timestamp())

    def __str__(self) -> str:
        return f"{self.start:%Y-%m-%d}..{self.end:%Y-%m-%d}"
