"""Upload report files to Google Drive, each batch in its own timestamped folder.

Setup (one time, on the user's machine):
  1. Google Cloud Console -> enable Drive API -> create OAuth client (Desktop app).
  2. Download the client JSON, save it here as `drive_credentials.json`.
  3. First upload (or the "Ket noi Drive" button) opens a browser to grant access; the token is
     cached in `drive_token.json` so later runs are non-interactive.

We request the `drive.file` scope only — the app can touch just the files and folders it creates,
not the rest of the user's Drive.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CREDENTIALS_FILE = BASE / "drive_credentials.json"
TOKEN_FILE = BASE / "drive_token.json"
SCOPES = ["https://www.googleapis.com/auth/drive.file"]
FOLDER_MIME = "application/vnd.google-apps.folder"
# Root folder that holds every batch folder, so Drive stays tidy.
ROOT_FOLDER_NAME = "Shopee Affiliate Reports"


class DriveNotConfigured(RuntimeError):
    pass


def is_configured() -> bool:
    return CREDENTIALS_FILE.is_file()


def is_connected() -> bool:
    return TOKEN_FILE.is_file()


def _load_creds():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if not TOKEN_FILE.is_file():
        return None
    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json())
    return creds


def client_type() -> str:
    """'web' or 'installed' (Desktop). Decides which OAuth flow we run."""
    data = json.loads(CREDENTIALS_FILE.read_text())
    return "web" if "web" in data else "installed"


def web_redirect_uri() -> str:
    """The exact redirect URI registered on the web OAuth client (must match to the char)."""
    data = json.loads(CREDENTIALS_FILE.read_text())
    uris = data.get("web", {}).get("redirect_uris") or []
    if not uris:
        raise DriveNotConfigured("OAuth client 'web' khong co redirect_uris.")
    return uris[0]


def web_auth_url(redirect_uri: str) -> tuple[str, str, str]:
    """Build the Google consent URL for the web flow. Returns (url, state, code_verifier).

    The flow uses PKCE, so the code_verifier generated here MUST be replayed at token exchange
    (a fresh Flow instance in the callback would otherwise fail with 'Missing code verifier').
    """
    from google_auth_oauthlib.flow import Flow

    flow = Flow.from_client_secrets_file(
        str(CREDENTIALS_FILE), scopes=SCOPES, redirect_uri=redirect_uri, autogenerate_code_verifier=True
    )
    # access_type=offline + prompt=consent so we get a refresh_token for later headless runs.
    url, state = flow.authorization_url(access_type="offline", include_granted_scopes="true", prompt="consent")
    return url, state, flow.code_verifier


def web_exchange(
    redirect_uri: str, authorization_response: str, state: str | None = None, code_verifier: str | None = None
) -> None:
    """Exchange the callback URL for a token and save it."""
    from google_auth_oauthlib.flow import Flow

    # localhost callback is http, which oauthlib rejects by default; allow it for this loopback flow.
    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
    flow = Flow.from_client_secrets_file(
        str(CREDENTIALS_FILE), scopes=SCOPES, redirect_uri=redirect_uri, state=state
    )
    flow.code_verifier = code_verifier  # replay the PKCE verifier from the auth step
    flow.fetch_token(authorization_response=authorization_response)
    TOKEN_FILE.write_text(flow.credentials.to_json())


def authenticate() -> None:
    """Desktop (installed) OAuth consent — opens a browser and runs a local server."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not is_configured():
        raise DriveNotConfigured("Thieu drive_credentials.json.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), SCOPES)
    creds = flow.run_local_server(port=0)
    TOKEN_FILE.write_text(creds.to_json())


def _service():
    from googleapiclient.discovery import build

    if not is_configured():
        raise DriveNotConfigured("Thieu drive_credentials.json")
    creds = _load_creds()
    if not creds or not creds.valid:
        raise DriveNotConfigured("Chua ket noi Drive. Bam 'Ket noi Drive' de dang nhap.")
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _ensure_root(service) -> str:
    q = (
        f"name = '{ROOT_FOLDER_NAME}' and mimeType = '{FOLDER_MIME}' "
        "and trashed = false and 'root' in parents"
    )
    found = service.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
    if found:
        return found[0]["id"]
    meta = {"name": ROOT_FOLDER_NAME, "mimeType": FOLDER_MIME, "parents": ["root"]}
    return service.files().create(body=meta, fields="id").execute()["id"]


def _create_folder(service, name: str, parent: str) -> dict:
    meta = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent]}
    return service.files().create(body=meta, fields="id, webViewLink").execute()


def upload_files(paths: list[Path], folder_name: str, log=lambda s: None) -> dict:
    """Create `folder_name` under the root folder and upload every path into it.

    Returns {folder_id, link, count}.
    """
    from googleapiclient.http import MediaFileUpload

    service = _service()
    root_id = _ensure_root(service)
    folder = _create_folder(service, folder_name, root_id)
    folder_id = folder["id"]

    count = 0
    for p in paths:
        p = Path(p)
        if not p.is_file():
            continue
        media = MediaFileUpload(
            str(p),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            resumable=False,
        )
        service.files().create(
            body={"name": p.name, "parents": [folder_id]}, media_body=media, fields="id"
        ).execute()
        count += 1
        log(f"    upload Drive: {p.name}")

    link = folder.get("webViewLink") or f"https://drive.google.com/drive/folders/{folder_id}"
    return {"folder_id": folder_id, "link": link, "count": count}


def batch_folder_name(now: dt.datetime) -> str:
    """A real-time timestamp folder name (safe for Drive)."""
    return now.strftime("%Y-%m-%d %H-%M-%S")
