"""Read-only live check of the Google integrations. Creates nothing.

Run:  uv run python -m app.integrations.smoke
"""

import asyncio
from datetime import UTC, datetime, timedelta

from app.core.config import get_settings
from app.integrations.calendar import GoogleCalendarClient
from app.integrations.gmail import GmailClient
from app.integrations.google_auth import load_credentials


async def main() -> None:
    settings = get_settings()
    creds = load_credentials()

    gmail = GmailClient.from_credentials(creds)
    emails = await gmail.list_new_messages(settings.gmail_query, max_results=3)
    print(f"Gmail OK - query '{settings.gmail_query}' returned {len(emails)} message(s)")
    for e in emails:
        print(f"  - from {e.sender_email.split('@')[-1]!r:25} subject: {e.subject[:50]!r}"
              f" body chars: {len(e.body)}")

    cal = GoogleCalendarClient.from_credentials(creds, settings.calendar_id, settings.timezone)
    now = datetime.now(UTC)
    busy = await cal.find_busy(now, now + timedelta(days=7))
    print(f"Calendar OK - {len(busy)} busy slot(s) in the next 7 days")


if __name__ == "__main__":
    asyncio.run(main())
