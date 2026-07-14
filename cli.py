#!/usr/bin/env python3
"""Headless report pull — for cron / scheduled runs.

    python cli.py --days 1          # yesterday + today's partial
    python cli.py --start 2026-07-01 --end 2026-07-13
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

from shopee import batch
from shopee.api import ReportWindow
from shopee.session import list_sessions
from shopee.settings import load_settings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=1, help="so ngay gan nhat (mac dinh 1)")
    ap.add_argument("--start", help="YYYY-MM-DD")
    ap.add_argument("--end", help="YYYY-MM-DD")
    ap.add_argument("--concurrency", type=int, help="so luong chay cung luc (ghi de cai dat)")
    ap.add_argument("--gap-min", type=float, help="nghi toi thieu giua cac lan mo profile (giay)")
    ap.add_argument("--gap-max", type=float, help="nghi toi da giua cac lan mo profile (giay)")
    args = ap.parse_args()

    settings = load_settings()
    if args.concurrency is not None:
        settings.concurrency = args.concurrency
    if args.gap_min is not None:
        settings.gap_min = args.gap_min
    if args.gap_max is not None:
        settings.gap_max = args.gap_max
    settings = settings.sanitized()

    if args.start and args.end:
        window = ReportWindow(dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end))
    else:
        window = ReportWindow.last_n_days(args.days)

    if not list_sessions():
        print("Chua co session nao. Chay `python app.py` de them.", file=sys.stderr)
        return 1

    print(f"Khoang bao cao: {window}")
    try:
        result = batch.run_batch(window, settings, log=print, source="cli")
    except Exception as exc:
        print(f"Loi: {exc}", file=sys.stderr)
        return 1

    print(f"\nDa tao {len(result['files'])} file.")
    if result.get("drive") and result["drive"].get("link"):
        print(f"Drive: {result['drive']['link']}")
    if result["expired"]:
        print(f"\nCAN DANG NHAP LAI / CAPTCHA: {', '.join(result['expired'])}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
