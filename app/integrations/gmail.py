"""Gmail client: read messages, create drafts. Deliberately has NO send method."""

import asyncio
import base64
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any

from bs4 import BeautifulSoup

from app.integrations.base import IncomingEmail

MAX_BODY_CHARS = 20_000

# Inline styles commonly used to hide text from humans but not from an LLM
# (a classic prompt-injection trick). We drop those elements entirely.
_HIDDEN_STYLE_MARKERS = (
    "display:none",
    "visibility:hidden",
    "font-size:0",
    "opacity:0",
    "max-height:0",
)


def _b64url_decode(data: str) -> str:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head", "title", "meta", "noscript"]):
        tag.decompose()
    for tag in soup.find_all(style=True):
        if tag.decomposed:
            continue
        style = tag["style"].replace(" ", "").lower()
        if any(marker in style for marker in _HIDDEN_STYLE_MARKERS):
            tag.decompose()
    for tag in soup.find_all(attrs={"hidden": True}):
        if not tag.decomposed:
            tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def extract_body(payload: dict[str, Any]) -> str:
    """Prefer text/plain; fall back to cleaned text/html. Walks nested multiparts."""
    plain: list[str] = []
    html: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if part.get("filename"):  # attachment
            return
        if data and mime == "text/plain":
            plain.append(_b64url_decode(data))
        elif data and mime == "text/html":
            html.append(_b64url_decode(data))
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(payload)
    body = "\n".join(plain).strip() if plain else html_to_text("\n".join(html))
    return body[:MAX_BODY_CHARS]


def parse_message(message: dict[str, Any]) -> IncomingEmail:
    """Turn a Gmail API `messages.get(format='full')` response into an IncomingEmail."""
    payload = message.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}

    sender_name, sender_email = parseaddr(headers.get("from", ""))

    received_at: datetime
    if "internalDate" in message:
        received_at = datetime.fromtimestamp(int(message["internalDate"]) / 1000, tz=UTC)
    else:
        try:
            received_at = parsedate_to_datetime(headers["date"])
        except (KeyError, TypeError, ValueError):
            received_at = datetime.now(UTC)

    return IncomingEmail(
        gmail_id=message["id"],
        thread_id=message.get("threadId"),
        sender_email=sender_email.lower(),
        sender_name=sender_name or None,
        subject=headers.get("subject", "(no subject)"),
        body=extract_body(payload),
        received_at=received_at,
        message_id_header=headers.get("message-id"),
    )


def build_reply_mime(
    *, to: str, subject: str, body: str, in_reply_to: str | None = None
) -> str:
    """Build a base64url-encoded RFC 822 message for drafts.create."""
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


class GmailClient:
    """Async wrapper around the (synchronous) Google API client."""

    def __init__(self, service: Any):
        self._service = service

    @classmethod
    def from_credentials(cls, creds: Any) -> "GmailClient":
        from googleapiclient.discovery import build

        return cls(build("gmail", "v1", credentials=creds, cache_discovery=False))

    async def list_new_messages(self, query: str, max_results: int = 20) -> list[IncomingEmail]:
        def _fetch() -> list[IncomingEmail]:
            users = self._service.users()
            resp = users.messages().list(userId="me", q=query, maxResults=max_results).execute()
            out = []
            for ref in resp.get("messages", []):
                full = users.messages().get(userId="me", id=ref["id"], format="full").execute()
                out.append(parse_message(full))
            return out

        return await asyncio.to_thread(_fetch)

    async def create_draft(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
    ) -> str:
        message: dict[str, Any] = {
            "raw": build_reply_mime(to=to, subject=subject, body=body, in_reply_to=in_reply_to)
        }
        if thread_id:
            message["threadId"] = thread_id

        def _create() -> str:
            draft = (
                self._service.users()
                .drafts()
                .create(userId="me", body={"message": message})
                .execute()
            )
            return draft["id"]

        return await asyncio.to_thread(_create)
