"""One batch = download every session's report, write files, optionally upload to Drive, and
notify Telegram. Shared by the dashboard, the CLI, and the scheduler so behaviour is identical.
"""

from __future__ import annotations

import datetime as dt

from . import drive, notify, runner
from .api import ReportWindow
from .report import OUTPUT_DIR, write_reports
from .session import Session, list_sessions


def run_batch(window: ReportWindow, settings, log=lambda s: None, slugs=None, source="manual", should_stop=lambda: False, pause_manager=None) -> dict:
    """Run a full batch. Returns a result dict; sends Telegram notifications per settings."""
    sessions = [Session.load(s) for s in slugs] if slugs else list_sessions()
    if not sessions:
        raise RuntimeError("Chua co session nao.")

    per_account, expired = runner.run_downloads(
        sessions, window, settings, log=log, should_stop=should_stop, pause_manager=pause_manager
    )
    stopped = should_stop()

    if expired:
        notify.notify_error(
            settings,
            f"[{source}] {len(expired)} tai khoan loi (session het han / captcha), can fix tay:\n"
            + "\n".join(f"• {a}" for a in expired),
        )

    if not per_account:
        if stopped:
            return {"files": [], "expired": expired, "counts": {}, "window": str(window), "drive": None, "stopped": True}
        notify.notify_error(settings, f"[{source}] Khong tai duoc tai khoan nao ({window}).")
        raise RuntimeError("Khong tai duoc tai khoan nao. Tat ca session deu loi?")

    written = write_reports(per_account, window)
    files = [str(p.relative_to(OUTPUT_DIR)) for p in written.values()]
    result = {
        "files": files,
        "expired": expired,
        "counts": {acct: int(len(df)) for acct, df in per_account.items()},
        "window": str(window),
        "drive": None,
        "stopped": stopped,
    }

    # Don't push a half-finished batch to Drive when the user hit stop.
    if settings.drive_enabled and not stopped:
        result["drive"] = _upload(list(written.values()), settings, window, source, log)
    elif stopped:
        log("Da dung — bo qua upload Drive cho dot nay.")

    return result


def _upload(paths, settings, window, source, log) -> dict | None:
    if not drive.is_configured() or not drive.is_connected():
        notify.notify_error(settings, f"[{source}] Drive chua ket noi — khong upload duoc {len(paths)} file.")
        return {"error": "Drive chua ket noi"}
    try:
        folder = drive.batch_folder_name(dt.datetime.now())
        log(f"Upload {len(paths)} file len Drive, thu muc '{folder}'...")
        up = drive.upload_files(paths, folder, log=log)
        notify.notify_upload(
            settings,
            f"[{source}] Da upload {up['count']} file report ({window}) len Drive.\n"
            f"📁 {folder}\n🔗 {up['link']}",
        )
        return {"folder": folder, **up}
    except Exception as exc:
        notify.notify_error(settings, f"[{source}] Loi upload Drive: {exc}")
        return {"error": str(exc)}
