"""Google OAuth for Gmail + Calendar.

First run opens a browser to approve access and saves a refresh token to
GOOGLE_TOKEN_FILE. Later runs reuse (and auto-refresh) that token.

Run once per machine:   uv run python -m app.integrations.google_auth
"""

import json
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from app.core.config import get_settings

# Least privilege:
# - gmail.readonly : read messages
# - gmail.compose  : create drafts. (Google bundles "send" into this scope; our code
#                    has no send function at all, which is how draft-only is enforced.)
# - calendar.events: create events and read free/busy on the user's calendars
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.freebusy",
]


class GoogleAuthError(RuntimeError):
    pass


def load_credentials(interactive: bool = False) -> Credentials:
    """Return valid credentials. Opens the browser only when `interactive=True`."""
    settings = get_settings()
    token_path = Path(settings.google_token_file)
    creds_path = Path(settings.google_credentials_file)

    creds: Credentials | None = None
    if settings.google_token_json:
        # Cloud: the token comes from a secret env var (it already holds the client id,
        # client secret and refresh token, so credentials.json isn't needed there).
        creds = Credentials.from_authorized_user_info(json.loads(settings.google_token_json),
                                                      SCOPES)
        if not creds.valid and creds.refresh_token:
            creds.refresh(Request())
        return creds
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    elif interactive:
        if not creds_path.exists():
            raise GoogleAuthError(
                f"Missing {creds_path}. Download the OAuth client JSON from Google Cloud "
                "Console (Desktop app) and save it there."
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), SCOPES)
        # On Windows, Ctrl+C can't interrupt this wait, so give up on our own after 3 minutes.
        print("Opening browser for Google sign-in (times out after 3 minutes)...")
        creds = flow.run_local_server(port=0, prompt="consent", timeout_seconds=180)
        if creds is None:
            raise GoogleAuthError("Sign-in timed out or was blocked. Run the command again.")
    else:
        raise GoogleAuthError(
            "No valid Google token. Run: uv run python -m app.integrations.google_auth"
        )

    try:
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
    except OSError:
        # Read-only token file: the refreshed access token still works in memory;
        # it just isn't saved back to disk.
        pass
    return creds


def main() -> None:
    from googleapiclient.discovery import build

    creds = load_credentials(interactive=True)
    gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
    profile = gmail.users().getProfile(userId="me").execute()
    print(f"Signed in to Gmail as {profile['emailAddress']}")
    print(f"Messages in mailbox: {profile.get('messagesTotal')}")
    print(f"Token saved to {get_settings().google_token_file}")


if __name__ == "__main__":
    main()
