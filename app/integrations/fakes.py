"""In-memory stand-ins for Gmail and Calendar, used by tests and the eval script."""

from dataclasses import dataclass, field
from datetime import datetime

from app.integrations.base import BusySlot, CreatedEvent, IncomingEmail


@dataclass
class FakeDraft:
    draft_id: str
    to: str
    subject: str
    body: str
    thread_id: str | None
    in_reply_to: str | None


class FakeEmailProvider:
    def __init__(self, inbox: list[IncomingEmail] | None = None):
        self.inbox: list[IncomingEmail] = list(inbox or [])
        self.drafts: list[FakeDraft] = []

    async def list_new_messages(self, query: str, max_results: int = 20) -> list[IncomingEmail]:
        return self.inbox[:max_results]

    async def create_draft(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
    ) -> str:
        draft_id = f"draft-{len(self.drafts) + 1}"
        self.drafts.append(FakeDraft(draft_id, to, subject, body, thread_id, in_reply_to))
        return draft_id


@dataclass
class FakeCalendarProvider:
    busy: list[BusySlot] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)

    async def create_event(
        self,
        *,
        title: str,
        start: datetime,
        end: datetime,
        attendees: list[str],
        description: str = "",
    ) -> CreatedEvent:
        if end <= start:
            raise ValueError("end must be after start")
        event_id = f"event-{len(self.events) + 1}"
        self.events.append(
            {"id": event_id, "title": title, "start": start, "end": end, "attendees": attendees}
        )
        self.busy.append(BusySlot(start, end))
        return CreatedEvent(event_id=event_id, attendees=attendees)

    async def find_busy(self, start: datetime, end: datetime) -> list[BusySlot]:
        return [b for b in self.busy if b.start < end and b.end > start]
