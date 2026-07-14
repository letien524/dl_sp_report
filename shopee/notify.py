"""Telegram notifications. Uses urllib (stdlib) so we add no HTTP dependency."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request


def send_telegram(token: str, chat_id: str, text: str, disable_preview: bool = False) -> tuple[bool, str]:
    """Send a message. Returns (ok, detail). Never raises — notification must not break a run."""
    if not token or not chat_id:
        return False, "Chua cau hinh bot token / chat id"
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true" if disable_preview else "false",
        }
    ).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15) as resp:
            body = json.loads(resp.read().decode())
        if body.get("ok"):
            return True, "sent"
        return False, str(body.get("description", "loi khong ro"))
    except Exception as exc:
        return False, str(exc)


def notify_error(settings, text: str) -> None:
    if settings.telegram_enabled and settings.notify_on_error:
        send_telegram(settings.telegram_token, settings.telegram_chat_id, f"❌ <b>Shopee report</b>\n{text}")


def notify_upload(settings, text: str) -> None:
    if settings.telegram_enabled and settings.notify_on_upload:
        send_telegram(settings.telegram_token, settings.telegram_chat_id, f"✅ <b>Shopee report</b>\n{text}")


def notify_test(settings) -> tuple[bool, str]:
    return send_telegram(
        settings.telegram_token, settings.telegram_chat_id, "🔔 Test thong bao tu Shopee Report Tool — OK!"
    )
