"""Interfaces the agent depends on.

The agent only talks to these Protocols, so in tests we plug in fakes and in
production the real Google clients. Note what is *missing*: there is no
`send` method anywhere. The system can create drafts, never send mail.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class IncomingEmail:
    gmail_id: str
    thread_id: str | None
    sender_email: str
    sender_name: str | None
    subject: str
    body: str
    received_at: datetime
    message_id_header: str | None = None  # RFC 822 Message-ID, used for reply threading


@dataclass(frozen=True)
class BusySlot:
    start: datetime
    end: datetime


@dataclass
class CreatedEvent:
    event_id: str
    html_link: str | None = None
    attendees: list[str] = field(default_factory=list)


class EmailProvider(Protocol):
    async def list_new_messages(self, query: str, max_results: int = 20) -> list[IncomingEmail]: ...

    async def create_draft(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
    ) -> str:
        """Save a reply as a Gmail draft and return the draft id. Never sends."""
        ...


class CalendarProvider(Protocol):
    async def create_event(
        self,
        *,
        title: str,
        start: datetime,
        end: datetime,
        attendees: list[str],
        description: str = "",
    ) -> CreatedEvent: ...

    async def find_busy(self, start: datetime, end: datetime) -> list[BusySlot]: ...
