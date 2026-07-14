"""In-process daily scheduler. Runs a batch at a configured local time each day.

Kept simple on purpose: a background thread wakes every 30s, and when the wall-clock minute
matches `schedule_time` (and it hasn't already fired today), it runs one batch. This only fires
while the dashboard process is running — for a run that survives the app being closed, use the
CLI from cron/launchd instead (see README).
"""

from __future__ import annotations

import datetime as dt
import threading
import time
import traceback

from . import batch, notify
from .api import ReportWindow
from .settings import load_settings


class Scheduler:
    def __init__(self):
        self._thread: threading.Thread | None = None
        self._last_run_day: dt.date | None = None
        self._running = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def reload(self) -> None:
        # Settings are read fresh each tick, so nothing to do but re-arm today's fire if the time
        # was moved to a later slot. Clearing the guard lets it fire again today if appropriate.
        self._last_run_day = None

    def next_run_text(self) -> str:
        s = load_settings()
        if not s.schedule_enabled:
            return ""
        now = dt.datetime.now()
        h, m = (int(x) for x in s.schedule_time.split(":"))
        nxt = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if nxt <= now and self._last_run_day == now.date():
            nxt += dt.timedelta(days=1)
        elif nxt <= now:
            nxt += dt.timedelta(days=1)
        return nxt.strftime("%Y-%m-%d %H:%M")

    def _loop(self) -> None:
        while self._running:
            try:
                self._tick()
            except Exception:
                traceback.print_exc()
            time.sleep(30)

    def _tick(self) -> None:
        s = load_settings()
        if not s.schedule_enabled:
            return
        now = dt.datetime.now()
        if now.strftime("%H:%M") != s.schedule_time:
            return
        if self._last_run_day == now.date():
            return
        self._last_run_day = now.date()
        self._run(s)

    def _run(self, s) -> None:
        window = ReportWindow.last_n_days(s.schedule_days)
        print(f"[scheduler] Chay tu dong luc {dt.datetime.now():%Y-%m-%d %H:%M} ({window})")
        try:
            result = batch.run_batch(window, s, log=lambda m: print(f"[scheduler] {m}"), source="lich")
            print(f"[scheduler] Xong: {len(result['files'])} file")
        except Exception as exc:
            traceback.print_exc()
            notify.notify_error(s, f"[lich] Loi khi chay tu dong: {exc}")
