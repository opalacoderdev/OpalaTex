"""MCP server for Gmail: read mail and create drafts. It cannot send.

Tools:
- search_messages: search with Gmail's own query syntax.
- read_message: read one message (text, or text extracted from HTML) and list its attachments.
- read_thread: read every message of a conversation.
- list_labels: the account's labels.
- create_draft: create a draft (never sends it).

The OAuth scopes requested are gmail.readonly and gmail.compose; there is no send scope,
so the server cannot send mail even if asked to.

Setup (once):
1. In Google Cloud Console create an OAuth client of type "Desktop app", with the Gmail API
   enabled, and download its JSON.
2. Save it as ``credentials.json`` in the data folder (``~/.gmail_mcp`` by default, or the
   folder named by the GMAIL_MCP_HOME environment variable).
3. Run ``python server.py --auth`` once. A browser opens to authorize the account and the
   token is saved next to credentials.json, readable only by you.

The data folder is deliberately outside the plugin folder, so reinstalling or updating the
plugin never touches your credentials.
"""

from __future__ import annotations

import base64
import html
import os
import re
import stat
import sys
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

DATA_DIR = Path(os.environ.get("GMAIL_MCP_HOME") or Path.home() / ".gmail_mcp")
CREDENTIALS_FILE = Path(os.environ.get("GMAIL_CREDENTIALS") or DATA_DIR / "credentials.json")
TOKEN_FILE = Path(os.environ.get("GMAIL_TOKEN") or DATA_DIR / "token.json")

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
]

_MAX_RESULTS = 50
_DEFAULT_BODY_CHARS = 20000

mcp = FastMCP("gmail")
_service = None


class NotAuthorized(RuntimeError):
    pass


def _save_token(creds) -> None:
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    try:
        TOKEN_FILE.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def authorize() -> None:
    """Run the browser consent flow and store the token. Used by ``--auth`` only."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not CREDENTIALS_FILE.is_file():
        raise SystemExit(f"credentials.json not found at {CREDENTIALS_FILE}. See the setup steps in this file's docstring.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), SCOPES)
    _save_token(flow.run_local_server(port=0))
    print(f"Authorized. Token saved to {TOKEN_FILE}")


def _get_service():
    """The Gmail API client. Never opens a browser: a tool call must not block on consent."""
    global _service
    if _service is not None:
        return _service
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    if not TOKEN_FILE.is_file():
        raise NotAuthorized(
            f"Gmail is not authorized yet. Put credentials.json in {DATA_DIR} and run "
            f"`python {Path(__file__).resolve()} --auth` once."
        )
    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if not creds.valid:
        if not (creds.expired and creds.refresh_token):
            raise NotAuthorized("The saved Gmail token is unusable. Run the server with --auth again.")
        try:
            creds.refresh(Request())
        except RefreshError as exc:
            raise NotAuthorized(f"Google rejected the saved token ({exc}). Run the server with --auth again.") from exc
        _save_token(creds)
    _service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return _service


def _header(headers: list[dict], name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style).*?</\1>", "", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", "", markup))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def _walk(payload: dict):
    yield payload
    for part in payload.get("parts") or []:
        yield from _walk(part)


def _body_text(payload: dict) -> str:
    """The plain-text part if there is one, else the HTML part reduced to text."""
    parts = list(_walk(payload))
    for wanted in ("text/plain", "text/html"):
        chunks = [
            _decode(p["body"]["data"]) for p in parts
            if p.get("mimeType") == wanted and not p.get("filename") and p.get("body", {}).get("data")
        ]
        if chunks:
            text = "\n".join(chunks)
            return _html_to_text(text) if wanted == "text/html" else text
    return ""


def _attachments(payload: dict) -> list[dict[str, Any]]:
    return [
        {"filename": p["filename"], "mime_type": p.get("mimeType", ""), "size": p.get("body", {}).get("size", 0)}
        for p in _walk(payload) if p.get("filename")
    ]


def _message(msg: dict, max_chars: int) -> dict[str, Any]:
    payload = msg.get("payload", {})
    headers = payload.get("headers", [])
    body = _body_text(payload)
    truncated = len(body) > max_chars
    return {
        "id": msg["id"],
        "threadId": msg.get("threadId"),
        "from": _header(headers, "From"),
        "to": _header(headers, "To"),
        "cc": _header(headers, "Cc"),
        "subject": _header(headers, "Subject"),
        "date": _header(headers, "Date"),
        "labels": msg.get("labelIds", []),
        "body": body[:max_chars],
        "body_truncated": truncated,
        "attachments": _attachments(payload),
    }


@mcp.tool()
def search_messages(query: str = "", max_results: int = 10) -> list[dict[str, Any]]:
    """Search messages with Gmail's query syntax (e.g. 'from:ana is:unread newer_than:7d').

    Returns id, threadId, from, subject, date, snippet and labels, newest first.
    """
    service = _get_service()
    found = service.users().messages().list(
        userId="me", q=query, maxResults=max(1, min(max_results, _MAX_RESULTS))
    ).execute().get("messages", [])
    results: list[dict[str, Any]] = []
    batch = service.new_batch_http_request()

    def collect(_request_id, response, exception):
        if exception is not None or response is None:
            return
        headers = response.get("payload", {}).get("headers", [])
        results.append({
            "id": response["id"], "threadId": response.get("threadId"),
            "from": _header(headers, "From"), "subject": _header(headers, "Subject"),
            "date": _header(headers, "Date"), "snippet": response.get("snippet", ""),
            "labels": response.get("labelIds", []),
            "_order": int(response.get("internalDate", 0)),
        })

    for m in found:
        batch.add(
            service.users().messages().get(
                userId="me", id=m["id"], format="metadata", metadataHeaders=["From", "Subject", "Date"]),
            callback=collect,
        )
    if found:
        batch.execute()
    results.sort(key=lambda r: r.pop("_order"), reverse=True)
    return results


@mcp.tool()
def read_message(message_id: str, max_chars: int = _DEFAULT_BODY_CHARS) -> dict[str, Any]:
    """Read a message by id (from search_messages): headers, the text body (HTML is converted to
    text when there is no plain part), labels and the names of its attachments."""
    msg = _get_service().users().messages().get(userId="me", id=message_id, format="full").execute()
    return _message(msg, max(1, max_chars))


@mcp.tool()
def read_thread(thread_id: str, max_chars: int = 8000) -> dict[str, Any]:
    """Read a whole conversation by threadId, oldest message first. `max_chars` limits each body."""
    thread = _get_service().users().threads().get(userId="me", id=thread_id, format="full").execute()
    return {"id": thread_id, "messages": [_message(m, max(1, max_chars)) for m in thread.get("messages", [])]}


@mcp.tool()
def list_labels() -> list[str]:
    """The names of the account's labels."""
    resp = _get_service().users().labels().list(userId="me").execute()
    return sorted(label["name"] for label in resp.get("labels", []))


@mcp.tool()
def create_draft(to: str, subject: str, body: str, cc: str = "", reply_to_thread_id: str = "") -> dict[str, Any]:
    """Create a draft in Gmail. It is NOT sent: the user reviews and sends it from Gmail.

    `to` and `cc` take comma-separated addresses. Pass `reply_to_thread_id` to attach the draft
    to an existing conversation.
    """
    if not to.strip():
        raise ValueError("`to` is required.")
    if re.search(r"[\r\n]", to + cc + subject):
        raise ValueError("`to`, `cc` and `subject` must be single-line.")
    mime = MIMEText(body, "plain", "utf-8")
    mime["to"] = to
    if cc:
        mime["cc"] = cc
    mime["subject"] = subject
    message: dict[str, Any] = {"raw": base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")}
    if reply_to_thread_id:
        message["threadId"] = reply_to_thread_id
    draft = _get_service().users().drafts().create(userId="me", body={"message": message}).execute()
    return {"draft_id": draft.get("id"), "status": "draft created (not sent)"}


if __name__ == "__main__":
    if "--auth" in sys.argv[1:]:
        authorize()
    else:
        mcp.run()
