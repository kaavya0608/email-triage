"""Google Calendar client: create events and check free/busy."""

import asyncio
from datetime import datetime
from typing import Any

from app.integrations.base import BusySlot, CreatedEvent


class GoogleCalendarClient:
    def __init__(self, service: Any, calendar_id: str = "primary", timezone: str = "UTC"):
        self._service = service
        self._calendar_id = calendar_id
        self._timezone = timezone

    @classmethod
    def from_credentials(
        cls, creds: Any, calendar_id: str = "primary", timezone: str = "UTC"
    ) -> "GoogleCalendarClient":
        from googleapiclient.discovery import build

        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return cls(service, calendar_id, timezone)

    async def create_event(
        self,
        *,
        title: str,
        start: datetime,
        end: datetime,
        attendees: list[str],
        description: str = "",
    ) -> CreatedEvent:
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("start and end must be timezone-aware")
        if end <= start:
            raise ValueError("end must be after start")

        body = {
            "summary": title,
            "description": description,
            "start": {"dateTime": start.isoformat(), "timeZone": self._timezone},
            "end": {"dateTime": end.isoformat(), "timeZone": self._timezone},
            "attendees": [{"email": a} for a in attendees],
        }

        def _insert() -> dict[str, Any]:
            # sendUpdates="none": the event lands on YOUR calendar, but no invite
            # emails go out automatically. A human decides when to notify people.
            return (
                self._service.events()
                .insert(calendarId=self._calendar_id, body=body, sendUpdates="none")
                .execute()
            )

        created = await asyncio.to_thread(_insert)
        return CreatedEvent(
            event_id=created["id"], html_link=created.get("htmlLink"), attendees=attendees
        )

    async def find_busy(self, start: datetime, end: datetime) -> list[BusySlot]:
        body = {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "items": [{"id": self._calendar_id}],
        }

        def _query() -> dict[str, Any]:
            return self._service.freebusy().query(body=body).execute()

        resp = await asyncio.to_thread(_query)
        busy = resp.get("calendars", {}).get(self._calendar_id, {}).get("busy", [])
        return [
            BusySlot(datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"]))
            for b in busy
        ]
