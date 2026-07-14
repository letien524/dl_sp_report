"""Orchestrate report downloads across accounts — shared by the dashboard and the CLI.

Concurrency model:
  - At most `settings.concurrency` profiles are open at the same time (a semaphore).
  - Launches are staggered: before opening the NEXT profile we wait a random gap in
    [gap_min, gap_max]. So even at high concurrency, browsers don't all pop up in the same
    instant, and from Shopee's side the account activity is spread out rather than synchronised.

Each account still fetches through its own real Chrome (fetcher.fetch_report), so the per-request
fingerprint is unchanged. Concurrency only affects how many run in parallel and the launch spacing.
"""

from __future__ import annotations

import random
import threading
import time

from . import fetcher, humanize
from .api import NeedsHuman, ReportWindow, SessionExpired
from .report import flatten
from .session import Session


def _sleep_cancellable(secs: float, should_stop) -> None:
    end = time.time() + secs
    while time.time() < end:
        if should_stop():
            return
        time.sleep(min(0.5, max(0.0, end - time.time())))


def run_downloads(
    sessions: list[Session], window: ReportWindow, settings, log=lambda s: None,
    should_stop=lambda: False, pause_manager=None,
):
    """Fetch + flatten every session's report. Returns (per_account, expired).

    Cancellable: `should_stop()` is checked before launching each account and during the gap
    between accounts. Accounts already running finish their current one (and stop paging early),
    so whatever completed before the stop is still returned and saved.

    If `pause_manager` is given, a captcha pauses that one account (its Chrome window stays open)
    and, crucially, RELEASES its concurrency slot so other profiles keep opening while the user
    solves it. When the user resumes, that account finishes.
    """
    ordered = humanize.shuffled(sessions)
    total = len(ordered)
    concurrency = max(1, min(settings.concurrency, total))

    per_account: dict = {}
    expired: list[str] = []
    lock = threading.Lock()
    slots = threading.Semaphore(concurrency)
    launched = 0  # counts how many have started, guarded by launch_lock
    launch_lock = threading.Lock()

    log(f"Bat dau: {total} tai khoan, {concurrency} luong, nghi {settings.gap_min:.0f}-{settings.gap_max:.0f}s giua cac lan mo.")

    def worker(idx: int, s: Session):
        nonlocal launched
        slot_held = [True]

        def release_slot():
            if slot_held[0]:
                slot_held[0] = False
                slots.release()

        def on_captcha(account, page):
            # Free the slot so other profiles keep opening while this one waits for the human.
            release_slot()
            pause = pause_manager.add(account)
            log(f"  {account}: GAP CAPTCHA — dang cho ban giai va bam 'Tiep tuc'...")
            return pause_manager.wait(pause, should_stop)

        hook = on_captcha if pause_manager is not None else None
        try:
            log(f"[{idx + 1}/{total}] Mo: {s.account} ({window})")
            try:
                rows = fetcher.fetch_report(s, window, log=log, should_stop=should_stop, on_captcha=hook)
            except NeedsHuman as exc:
                with lock:
                    expired.append(s.account)
                log(f"  {s.account}: CAPTCHA/XAC MINH — bo qua, can fix tay ({exc})")
                return
            except SessionExpired as exc:
                with lock:
                    expired.append(s.account)
                log(f"  {s.account}: SESSION HET HAN — bo qua ({exc})")
                return
            except Exception as exc:
                with lock:
                    expired.append(s.account)
                log(f"  {s.account}: LOI — bo qua ({exc})")
                return
            df = flatten(rows, s.account)
            with lock:
                per_account[s.account] = df
            log(f"  {s.account}: {len(rows)} checkout")
        finally:
            release_slot()

    threads: list[threading.Thread] = []
    for idx, s in enumerate(ordered):
        if should_stop():
            log("Da dung — khong mo them tai khoan moi.")
            break
        slots.acquire()  # block until a slot frees up (respects concurrency)
        if should_stop():
            slots.release()
            log("Da dung — khong mo them tai khoan moi.")
            break
        # Space out launches: wait a random gap before opening each profile after the first.
        with launch_lock:
            if launched > 0:
                gap = random.uniform(settings.gap_min, settings.gap_max)
                log(f"  ...nghi {gap:.0f}s truoc khi mo profile tiep theo")
                _sleep_cancellable(gap, should_stop)
            launched += 1
        if should_stop():
            slots.release()
            break
        t = threading.Thread(target=worker, args=(idx, s), daemon=True)
        t.start()
        threads.append(t)

    for t in threads:
        t.join()

    return per_account, expired
