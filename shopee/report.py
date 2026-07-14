"""Flatten the conversion report into spreadsheets: one file per account, plus a combined one."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd

from .api import JAKARTA, ReportWindow

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"

# Shopee returns money and rates as integers scaled by 1e5 (item_price 2900000000 == Rp 29,000).
SCALE = 100_000
MONEY_FIELDS = {
    "item_price",
    "actual_amount",
    "refunded_amount",
    "item_commission",
    "capped_brand_commission",
    "gross_commission",
    "capped_commission",
    "total_brand_commission",
    "estimated_total_commission",
    "estimated_total_commission_with_mcn",
}

COLUMNS = [
    "Tai khoan",
    "Thoi gian dat hang",
    "Thoi gian click",
    "Ma checkout",
    "Ma don hang",
    "Trang thai don",
    "Trang thai san pham",
    "Shop",
    "Ten san pham",
    "Ma san pham",
    "So luong",
    "Gia (Rp)",
    "Thanh tien (Rp)",
    "Hoa hong san pham (Rp)",
    "Hoa hong uoc tinh don (Rp)",
    "Nganh hang",
    "Affiliate",
    "Thiet bi",
    "Nguon",
]


def _ts(epoch) -> str:
    try:
        epoch = int(epoch)
    except (TypeError, ValueError):
        return ""
    if epoch <= 0:
        return ""
    return dt.datetime.fromtimestamp(epoch, JAKARTA).strftime("%Y-%m-%d %H:%M:%S")


def _money(value) -> float:
    try:
        return round(float(value) / SCALE, 2)
    except (TypeError, ValueError):
        return 0.0


def flatten(rows: list[dict], account: str) -> pd.DataFrame:
    """One spreadsheet row per purchased item — the grain the Shopee UI export uses."""
    records = []
    for row in rows:
        base = {
            "Tai khoan": account,
            "Thoi gian dat hang": _ts(row.get("purchase_time")),
            "Thoi gian click": _ts(row.get("click_time")),
            "Ma checkout": str(row.get("checkout_id") or ""),
            "Hoa hong uoc tinh don (Rp)": _money(row.get("estimated_total_commission")),
            "Affiliate": row.get("affiliate_name") or "",
            "Thiet bi": row.get("device") or "",
            "Nguon": row.get("internal_source") or row.get("direct_source") or "",
        }
        orders = row.get("orders") or []
        if not orders:
            records.append({**base, "Trang thai don": row.get("checkout_status") or ""})
            continue
        for order in orders:
            order_ctx = {
                "Ma don hang": order.get("order_sn") or "",
                "Trang thai don": order.get("order_status") or row.get("checkout_status") or "",
            }
            items = order.get("items") or []
            if not items:
                records.append({**base, **order_ctx})
                continue
            for item in items:
                category = " > ".join(
                    part
                    for part in (
                        item.get("global_category_lv1_name"),
                        item.get("global_category_lv2_name"),
                        item.get("global_category_lv3_name"),
                    )
                    if part
                )
                records.append(
                    {
                        **base,
                        **order_ctx,
                        "Trang thai san pham": item.get("display_item_status") or item.get("item_status") or "",
                        "Shop": item.get("shop_name") or "",
                        "Ten san pham": item.get("item_name") or "",
                        "Ma san pham": str(item.get("item_id") or ""),
                        "So luong": item.get("qty") or 0,
                        "Gia (Rp)": _money(item.get("item_price")),
                        "Thanh tien (Rp)": _money(item.get("actual_amount")),
                        "Hoa hong san pham (Rp)": _money(item.get("item_commission")),
                        "Nganh hang": category,
                    }
                )

    df = pd.DataFrame(records)
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""
    return df[COLUMNS]


def _autofit(writer: pd.ExcelWriter, sheet: str, df: pd.DataFrame) -> None:
    ws = writer.sheets[sheet]
    for idx, col in enumerate(df.columns, start=1):
        longest = max([len(str(col))] + [len(str(v)) for v in df[col].head(200)])
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = min(longest + 2, 48)
    ws.freeze_panes = "A2"


def write_reports(
    per_account: dict[str, pd.DataFrame],
    window: ReportWindow,
    outdir: Path = OUTPUT_DIR,
) -> dict[str, Path]:
    """Write one xlsx per account. Returns account -> path."""
    stamp = f"{window.start:%Y%m%d}_{window.end:%Y%m%d}"
    raw_dir = outdir / "per_account"
    raw_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    for account, df in per_account.items():
        slug = "".join(c if c.isalnum() else "_" for c in account).strip("_")[:40]
        path = raw_dir / f"{slug}_{stamp}.xlsx"
        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name="Report", index=False)
            _autofit(writer, "Report", df)
        written[account] = path

    return written
