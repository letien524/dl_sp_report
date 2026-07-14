"""Local dashboard: manage Shopee sessions and pull the daily reports."""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory

from . import batch, drive, fetcher, jobs, notify
from .api import ReportWindow
from .browser import grab_session_from_profile, login_interactively, open_real_profile
from .profiles import get_profile, list_profiles
from .report import OUTPUT_DIR
from .session import SESSION_DIR, Session, _normalise, list_sessions, parse_cookies, save_session
from .scheduler import Scheduler
from .settings import MAX_CONCURRENCY, load_settings, save_settings

app = Flask(__name__, template_folder="templates", static_folder=None)
_scheduler = Scheduler()


def _session_view(s: Session) -> dict:
    exp = s.expires_at()
    return {
        "slug": s.slug,
        "account": s.account,
        "source": s.source,
        "note": s.note,
        "cookies": len(s.cookies),
        "auth_cookies": len(s.auth_cookies),
        "imported_at": dt.datetime.fromtimestamp(s.imported_at).strftime("%Y-%m-%d %H:%M")
        if s.imported_at
        else "",
        "expires_at": dt.datetime.fromtimestamp(exp).strftime("%Y-%m-%d %H:%M") if exp else "khong ro",
        "days_left": round((exp - time.time()) / 86400, 1) if exp else None,
        "valid": s.looks_valid(),
        "can_open_profile": s.source == "chrome-profile" and bool(s.note),
    }


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/favicon.ico")
def favicon():
    # A tiny inline favicon so the browser stops logging a 404.
    return app.response_class(b"", mimetype="image/x-icon")


def _settings_view(s) -> dict:
    return {
        "concurrency": s.concurrency,
        "gap_min": s.gap_min,
        "gap_max": s.gap_max,
        "telegram_enabled": s.telegram_enabled,
        "telegram_token": s.telegram_token,
        "telegram_chat_id": s.telegram_chat_id,
        "notify_on_error": s.notify_on_error,
        "notify_on_upload": s.notify_on_upload,
        "drive_enabled": s.drive_enabled,
        "schedule_enabled": s.schedule_enabled,
        "schedule_time": s.schedule_time,
        "schedule_days": s.schedule_days,
    }


@app.get("/api/state")
def state():
    s = load_settings()
    return jsonify(
        {
            "sessions": [_session_view(x) for x in list_sessions()],
            "profiles": [
                {"dir": p.dir_name, "name": p.name, "email": p.email} for p in list_profiles()
            ],
            "files": _recent_files(),
            "settings": _settings_view(s),
            "max_concurrency": MAX_CONCURRENCY,
            "drive": {"configured": drive.is_configured(), "connected": drive.is_connected()},
            "next_run": _scheduler.next_run_text(),
        }
    )


@app.post("/api/settings")
def update_settings():
    body = request.get_json(force=True)
    try:
        s = save_settings(**body)
    except (TypeError, ValueError):
        return jsonify({"error": "Gia tri cai dat khong hop le"}), 400
    _scheduler.reload()
    return jsonify({"ok": True, "settings": _settings_view(s)})


@app.post("/api/telegram/test")
def telegram_test():
    body = request.get_json(force=True)
    # Test with the values in the form, not necessarily what's saved yet.
    s = load_settings()
    s.telegram_token = (body.get("telegram_token") or s.telegram_token).strip()
    s.telegram_chat_id = (body.get("telegram_chat_id") or s.telegram_chat_id).strip()
    ok, detail = notify.notify_test(s)
    return jsonify({"ok": ok, "detail": detail})


_oauth = {}  # holds {state, redirect} between the connect call and the callback


@app.post("/api/drive/connect")
def drive_connect():
    if not drive.is_configured():
        return jsonify({"error": "Thieu drive_credentials.json trong thu muc app"}), 400

    if drive.client_type() == "web":
        redirect_uri = drive.web_redirect_uri()
        url, state, code_verifier = drive.web_auth_url(redirect_uri)
        _oauth["state"] = state
        _oauth["redirect"] = redirect_uri
        _oauth["code_verifier"] = code_verifier
        return jsonify({"auth_url": url})

    # Desktop client: run the local-server consent flow in the background.
    def work(job: jobs.Job):
        job.say("Mo trinh duyet de dang nhap Google Drive...")
        drive.authenticate()
        job.say("Da ket noi Google Drive.")
        return {"connected": True}

    return jsonify({"job": jobs.start("drive-connect", work).id})


@app.get("/auth/callback")
def auth_callback():
    page = (
        "<html><head><meta charset='utf-8'><title>Google Drive</title>"
        "<style>body{font:16px -apple-system,sans-serif;text-align:center;padding:60px;color:#1a1d21}"
        ".ok{color:#12855a}.err{color:#d23b2f}</style></head><body>{body}</body></html>"
    )
    try:
        drive.web_exchange(
            _oauth.get("redirect", ""), request.url, _oauth.get("state"), _oauth.get("code_verifier")
        )
        body = "<h2 class='ok'>✅ Đã kết nối Google Drive</h2><p>Đóng tab này và quay lại app.</p>"
        return page.replace("{body}", body)
    except Exception as exc:
        body = f"<h2 class='err'>⚠️ Lỗi kết nối</h2><p>{exc}</p>"
        return page.replace("{body}", body), 400


def _recent_files() -> list[dict]:
    if not OUTPUT_DIR.is_dir():
        return []
    files = [f for f in OUTPUT_DIR.rglob("*.xlsx")]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return [
        {
            "name": f.name,
            "rel": str(f.relative_to(OUTPUT_DIR)),
            "size": f"{f.stat().st_size / 1024:.0f} KB",
            "at": dt.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
        }
        for f in files[:20]
    ]


@app.get("/download/<path:rel>")
def download_file(rel: str):
    return send_from_directory(OUTPUT_DIR, rel, as_attachment=True)


@app.post("/api/files/delete")
def delete_files():
    body = request.get_json(force=True)
    rels = body.get("rels") or []
    base = OUTPUT_DIR.resolve()
    deleted = []
    for rel in rels:
        target = (OUTPUT_DIR / rel).resolve()
        # Only delete real .xlsx files that live inside OUTPUT_DIR — guard against path traversal.
        if base not in target.parents or target.suffix != ".xlsx" or not target.is_file():
            continue
        target.unlink()
        deleted.append(rel)
    # Drop the per_account subfolder if it is now empty, so the file list stays tidy.
    sub = OUTPUT_DIR / "per_account"
    if sub.is_dir() and not any(sub.iterdir()):
        sub.rmdir()
    return jsonify({"ok": True, "deleted": deleted})


# --- session management ---------------------------------------------------------------


@app.post("/api/sessions/import")
def import_session():
    body = request.get_json(force=True)
    account = (body.get("account") or "").strip()
    raw = body.get("raw") or ""
    if not account:
        return jsonify({"error": "Chua nhap ten tai khoan"}), 400
    try:
        cookies = parse_cookies(raw)
    except Exception as exc:
        return jsonify({"error": f"Khong doc duoc session: {exc}"}), 400

    s = save_session(account, cookies, source="import", note=body.get("note", ""))
    if not s.auth_cookies:
        s.delete()
        return jsonify(
            {"error": "Session khong chua token dang nhap (SPC_EC/SPC_ST). Kiem tra lai noi dung dan vao."}
        ), 400
    return jsonify({"ok": True, "session": _session_view(s)})


@app.post("/api/sessions/from-profile")
def from_profile():
    body = request.get_json(force=True)
    dir_name = body.get("profile")
    profile = get_profile(dir_name)
    account = (body.get("account") or profile.name).strip()

    def work(job: jobs.Job):
        job.say(f"Mo ban sao cua {profile.dir_name}...")
        state = grab_session_from_profile(profile)
        if not state:
            raise RuntimeError(f"{profile.name}: chua dang nhap Shopee Affiliate ID trong profile nay")
        s = save_session(account, state["cookies"], source="chrome-profile", note=profile.dir_name)
        job.say(f"Da luu session cho '{account}' ({len(s.auth_cookies)} token)")
        return _session_view(s)

    return jsonify({"job": jobs.start("from-profile", work).id})


@app.post("/api/sessions/login")
def manual_login():
    body = request.get_json(force=True)
    account = (body.get("account") or "").strip()
    if not account:
        return jsonify({"error": "Chua nhap ten tai khoan"}), 400

    def work(job: jobs.Job):
        job.say("Da mo Chrome — hay dang nhap tai khoan trong cua so vua bat len...")
        state = login_interactively()
        if not state:
            raise RuntimeError("Het thoi gian cho dang nhap (5 phut) hoac ban da dong cua so")
        s = save_session(account, state["cookies"], source="manual-login")
        job.say(f"Dang nhap thanh cong, da luu session cho '{account}'")
        return _session_view(s)

    return jsonify({"job": jobs.start("login", work).id})


@app.post("/api/sessions/<slug>/check")
def check_session(slug: str):
    s = Session.load(slug)

    def work(job: jobs.Job):
        job.say("Mo Chrome de kiem tra session...")
        try:
            return fetcher.verify(s)
        except SessionExpired as exc:
            return {"alive": False, "detail": str(exc)}

    return jsonify({"job": jobs.start("check", work).id})


@app.post("/api/sessions/<slug>/open-profile")
def open_profile(slug: str):
    s = Session.load(slug)
    if not (s.source == "chrome-profile" and s.note):
        return jsonify({"error": "Session nay khong gan voi profile Chrome tren may"}), 400
    try:
        open_real_profile(get_profile(s.note))
    except KeyError:
        return jsonify({"error": f"Khong tim thay profile Chrome: {s.note}"}), 404
    return jsonify({"ok": True})


@app.post("/api/sessions/<slug>/refresh")
def refresh_session_ep(slug: str):
    s = Session.load(slug)

    def work(job: jobs.Job):
        job.say(f"Lam moi session: {s.account}")
        cookies = fetcher.refresh_session(s, log=job.say)
        s.cookies = _normalise(cookies)
        s.imported_at = time.time()
        s.save()
        job.say(f"Da cap nhat session ({len(s.auth_cookies)} token).")
        return _session_view(s)

    return jsonify({"job": jobs.start("refresh", work).id})


@app.post("/api/sessions/<slug>/rename")
def rename_session(slug: str):
    body = request.get_json(force=True)
    new_account = (body.get("account") or "").strip()
    if not new_account:
        return jsonify({"error": "Ten tai khoan khong duoc de trong"}), 400

    s = Session.load(slug)
    old_slug = s.slug
    s.account = new_account
    new_slug = s.slug

    # Renaming can change the slug, which is also the filename and the browser_state dir name.
    # Move both so the account keeps its device fingerprint. Refuse if the new slug collides.
    if new_slug != old_slug and (SESSION_DIR / f"{new_slug}.json").exists():
        return jsonify({"error": "Ten nay trung slug voi mot session khac, chon ten khac"}), 400

    s.save()
    if new_slug != old_slug:
        (SESSION_DIR / f"{old_slug}.json").unlink(missing_ok=True)
        old_bs = fetcher.BROWSER_STATE / old_slug
        new_bs = fetcher.BROWSER_STATE / new_slug
        if old_bs.is_dir() and not new_bs.exists():
            old_bs.rename(new_bs)
    return jsonify({"ok": True, "session": _session_view(s)})


@app.post("/api/sessions/<slug>/delete")
def delete_session(slug: str):
    Session.load(slug).delete()
    return jsonify({"ok": True})


# --- reports --------------------------------------------------------------------------


@app.post("/api/download")
def download_reports():
    body = request.get_json(force=True)
    if body.get("start") and body.get("end"):
        window = ReportWindow(
            start=dt.date.fromisoformat(body["start"]), end=dt.date.fromisoformat(body["end"])
        )
    else:
        window = ReportWindow.last_n_days(int(body.get("days") or 1))

    slugs = body.get("slugs") or None

    def work(job: jobs.Job):
        result = batch.run_batch(
            window, load_settings(), log=job.say, slugs=slugs, source="tay",
            should_stop=lambda: job.cancelled, pause_manager=job.pauses,
        )
        if result.get("stopped"):
            job.say(f"Da dung. Da luu {len(result['files'])} file cua cac tai khoan xong truoc do.")
        else:
            job.say(f"Xong. Da tao {len(result['files'])} file bao cao.")
        return result

    return jsonify({"job": jobs.start("download", work).id})


@app.post("/api/jobs/<job_id>/cancel")
def cancel_job(job_id: str):
    job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "khong tim thay job"}), 404
    job.cancel()
    return jsonify({"ok": True})


@app.post("/api/jobs/<job_id>/resume/<pause_id>")
def resume_pause(job_id: str, pause_id: str):
    job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "khong tim thay job"}), 404
    ok = job.pauses.resolve(pause_id)
    return jsonify({"ok": ok})


@app.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "khong tim thay job"}), 404
    return jsonify(job.as_dict())


def run(port: int = 5055) -> None:
    Path(OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
    _scheduler.start()
    print(f"\n  Shopee Report Tool  ->  http://127.0.0.1:{port}\n")
    app.run(port=port, debug=False, threaded=True)
