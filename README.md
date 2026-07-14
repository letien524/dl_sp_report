# Shopee Affiliate ID — tải báo cáo nhiều tài khoản

Tự động tải **Conversion Report** (`affiliate.shopee.co.id/report/conversion_report`) cho nhiều
tài khoản cùng lúc, mỗi tài khoản xuất ra một file Excel riêng.

## Chạy

**macOS / Linux:**
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python app.py        # mở dashboard: http://127.0.0.1:5055
```

**Windows (PowerShell):**
```powershell
python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py     # mở dashboard: http://127.0.0.1:5055
```

## Đa nền tảng (macOS + Windows)

Source tự nhận hệ điều hành (`shopee/chrome_paths.py`):

| | macOS | Windows |
|---|---|---|
| Thư mục profile | `~/Library/Application Support/Google/Chrome` | `%LOCALAPPDATA%\Google\Chrome\User Data` |
| File Chrome | `/Applications/Google Chrome.app/...` | `...\Google\Chrome\Application\chrome.exe` |
| Giải mã cookie | Keychain + AES-128-CBC | DPAPI + AES-256-GCM (`v10`) |

Luồng tải báo cáo chạy như nhau trên cả hai (clone profile → Chrome tự đọc cookie của nó). Riêng
việc **đọc giá trị cookie** để hiển thị/refresh: trên Windows hỗ trợ cookie `v10`; cookie
**App-Bound (`v20`, Chrome 127+)** không giải mã được → giá trị để trống (không ảnh hưởng tải báo
cáo cho session chrome-profile, vì luồng đó dùng cookie sẵn trong Chrome).

## Cách hoạt động

Tool làm việc trên **session**, không phải trên Chrome profile. Mỗi session là một tài khoản đã
đăng nhập, lưu ở `sessions/*.json`. Khi tải báo cáo, tool mở trang report thật trong Chrome rồi
lấy dữ liệu **từ bên trong trang đó** — xem mục "Chống phát hiện" bên dưới để hiểu vì sao không
dùng thư viện HTTP.

### Ba cách thêm session

| Cách | Dùng khi |
|---|---|
| Từ Chrome profile máy này | Tài khoản đã đăng nhập sẵn trong 1 profile Chrome trên máy |
| Đăng nhập thủ công | Session hết hạn, hoặc tài khoản chưa có trên máy |
| Import (dán cookie) | Tài khoản nằm ở **máy khác** — export bằng extension Cookie-Editor rồi dán vào |

Import nhận 4 định dạng, tự nhận dạng: Cookie-Editor/EditThisCookie JSON, Playwright
`storage_state`, cookie header (`SPC_EC=...; SPC_ST=...`), và Netscape `cookies.txt`.

### Sửa session lỗi (Mở profile thật → Refresh)

Khi một session bị lỗi (hết hạn / captcha):
1. Bấm **"Mở profile thật"** — mở đúng Chrome profile gốc trên máy.
2. Đăng nhập / giải captcha ngay trong cửa sổ đó (fix này lưu vào profile thật).
3. Bấm **"Refresh"** — tool đọc lại session mới nhất từ profile đã fix.

Cookie được đọc thẳng từ SQLite của Chrome (`shopee/chrome_cookies.py`), vì Playwright
`context.cookies()` trả rỗng với real-Chrome persistent context. Giá trị cookie được giải mã
qua khoá "Chrome Safe Storage" trong Keychain (macOS có thể hỏi cho phép 1 lần).

### Gặp captcha khi tải

- **Trên dashboard (có người):** tài khoản gặp captcha sẽ **tạm dừng** — cửa sổ Chrome của nó
  giữ nguyên để bạn giải captcha, và một nút **"Tiếp tục"** hiện ra. Trong lúc chờ, tài khoản đó
  **nhả slot** nên các profile khác vẫn tiếp tục mở tải bình thường. Giải xong bấm "Tiếp tục" là
  tài khoản đó chạy tiếp.
- **Chạy nền (CLI / lịch tự động, không có người):** không có ai giải nên tài khoản gặp captcha
  bị **bỏ qua và báo lỗi Telegram**; fix sau bằng "Mở profile thật" + "Refresh".

## Thông báo Telegram

Panel "Thông báo Telegram": bật, nhập bot token (@BotFather) + chat id, chọn báo-khi-lỗi và
báo-khi-upload. Nút **"Gửi tin test"** để kiểm tra. Không thêm dependency — gửi qua `urllib`.

## Upload Google Drive

Panel "Google Drive": mỗi đợt tải xong, các file được upload vào một thư mục con đặt tên theo
thời gian thực (`YYYY-MM-DD HH-MM-SS`) trong thư mục gốc "Shopee Affiliate Reports". Upload xong
sẽ bắn Telegram kèm link thư mục.

Chuẩn bị: tạo OAuth Desktop client trên Google Cloud (bật Drive API), tải JSON về đặt tên
`drive_credentials.json` trong thư mục app, rồi bấm **"Kết nối Drive"** (đăng nhập 1 lần, token
lưu ở `drive_token.json`). Scope chỉ `drive.file` — app chỉ đụng file nó tạo.

## Lịch tự động

Panel "Lịch tự động": bật, chọn giờ chạy + số ngày báo cáo. Scheduler trong app chạy đúng giờ
mỗi ngày (**khi app đang mở**). Muốn chạy kể cả khi đóng app, dùng CLI với cron/launchd.

## Chạy theo lịch

```bash
.venv/bin/python cli.py --days 1                          # 1 ngày gần nhất
.venv/bin/python cli.py --start 2026-07-01 --end 2026-07-13
.venv/bin/python cli.py --days 1 --concurrency 3 --gap-min 20 --gap-max 50  # ghi đè cài đặt
```

Không truyền cờ thì CLI dùng cài đặt đã lưu trong `settings.json` (chỉnh qua dashboard).
`--concurrency` số luồng song song (tối đa 8), `--gap-min`/`--gap-max` khoảng nghỉ giữa các
lần mở profile (giây).

Exit code `2` nghĩa là có tài khoản hết hạn session, cần vào dashboard đăng nhập lại.

## Chống phát hiện — điều quan trọng nhất

Shopee rất nghiêm ngặt; hành vi bất thường có thể bị khoá tài khoản vĩnh viễn. Tool được thiết
kế để **giống hành vi người thật ở tầng mạng**, không chỉ ở giao diện.

**Mọi request đều đi qua chính Chrome thật** (`shopee/fetcher.py`). Thay vì gọi API bằng thư
viện HTTP (như `requests`), tool mở trang report đã đăng nhập trong Chrome rồi gọi `fetch()`
**từ bên trong trang đó**. Request phát ra dùng đúng network stack của Chrome, nên không phân
biệt được với chính app web.

Đo thực tế cho thấy tại sao điều này bắt buộc:

| | `requests` (KHÔNG dùng) | Chrome thật (đang dùng) |
|---|---|---|
| Giao thức | HTTP/1.1 | **HTTP/2 (h2)** |
| JA3 (TLS) | `a48c0d5f…` (OpenSSL) | `4d23dbbf…` (Chrome) |
| JA4 | `t13d1812h1_…` | `t13d1517h2_…` |

Hai fingerprint khác hoàn toàn — Shopee dò được `requests`, không dò được cách này.

Các lớp bảo vệ khác:

- **Mỗi tài khoản chạy trong profile riêng** của nó (device fingerprint gắn đúng với tài khoản):
  session lấy từ Chrome profile → clone lại profile thật mỗi lần chạy; session import/đăng nhập
  tay → thư mục `browser_state/<slug>/` cố định, giữ device ổn định qua các ngày.
- **Mặc định tuần tự** (1 luồng) — an toàn nhất. Có thể tăng số luồng chạy song song trong
  panel "Cài đặt chạy", nhưng đó là đánh đổi rủi ro (xem cảnh báo bên dưới).
- **Pacing ngẫu nhiên** (`shopee/humanize.py`): dừng "đọc trang" 3–7s, giữa các trang 2–5s,
  cùng vài cử động chuột/cuộn. Thứ tự tài khoản được xáo trộn.
- **Nghỉ giữa các lần mở profile**: mặc định 25–75s ngẫu nhiên, chỉnh được trong Cài đặt chạy.
- **Điều hướng tự nhiên**: luôn vào trang report thật trước khi lấy dữ liệu (referer, sec-fetch,
  origin đều tự nhiên), để app tự khởi động và bắn request đầu tiên như người dùng bình thường.
- **Gặp 403/429 là dừng ngay**, không dồn dập.

## Hai chi tiết kỹ thuật đáng nhớ

1. **`--use-mock-keychain`** — Playwright mặc định truyền cờ này, khiến Chrome dùng khoá giả để
   giải mã cookie. Mọi profile sẽ trông như chưa đăng nhập. Phải `ignore_default_args` nó.
2. **Shopee chặn headless** — mọi luồng đều chạy Chrome có giao diện (headed).

Profile Chrome gốc không bao giờ bị mở trực tiếp: tool copy các file session ra thư mục tạm rồi
làm việc trên bản copy, nên bạn vẫn dùng Chrome bình thường trong lúc tool chạy.

**Đánh đổi:** vì mọi thứ qua Chrome thật + có nghỉ giữa các tài khoản, chạy 20 tài khoản mất
khoảng 15–25 phút. Đây là cái giá của an toàn — đừng giảm thời gian nghỉ trong `humanize.py`.

## Tiền tệ

Shopee trả số tiền dạng số nguyên nhân thang `100_000` (`item_price: 2900000000` = Rp 29.000).
`shopee/report.py` đã chia lại khi xuất Excel.
