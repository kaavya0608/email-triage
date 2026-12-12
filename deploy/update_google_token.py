"""Upload a fresh secrets/token.json to the Azure Container App and restart it.

While the Google OAuth app is in "testing" mode, refresh tokens expire after ~7 days.
When the live app starts answering 503 "Google unavailable":

    uv run python -m app.integrations.google_auth      # sign in again locally
    uv run python deploy/update_google_token.py        # push the new token to Azure

Works on Windows and macOS. Needs the Azure CLI (`az login`). Secret values are sent in a
temporary JSON body file, never on the command line, and are never printed.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RG = os.environ.get("AZ_RESOURCE_GROUP", "rg-email-triage")
APP = os.environ.get("AZ_CONTAINER_APP", "email-triage-api")
SECRET = "google-token"
API = "api-version=2024-03-01"
ROOT = Path(__file__).resolve().parent.parent


def az(*args: str) -> str:
    exe = shutil.which("az") or shutil.which("az.cmd")
    if not exe:
        sys.exit("Azure CLI not found. Install it and run `az login` first.")
    result = subprocess.run([exe, *args], capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"az {args[0]} failed:\n{result.stderr.strip()[-800:]}")
    return result.stdout.strip()


def main() -> None:
    token = (ROOT / "secrets" / "token.json").read_text(encoding="utf-8")
    json.loads(token)  # fail early on a broken file

    sub = az("account", "show", "--query", "id", "-o", "tsv")
    url = (f"https://management.azure.com/subscriptions/{sub}/resourceGroups/{RG}"
           f"/providers/Microsoft.App/containerApps/{APP}")

    # The secrets list is replaced as a whole, so read the current values first.
    current = json.loads(az("rest", "--method", "post", "--url", f"{url}/listSecrets?{API}"))
    secrets = [{"name": s["name"], "value": s["value"]} for s in current["value"]]
    if not any(s["name"] == SECRET for s in secrets):
        sys.exit(f"Container App has no secret named {SECRET!r}")
    for s in secrets:
        if s["name"] == SECRET:
            s["value"] = token

    body = {"properties": {"configuration": {"secrets": secrets}}}
    fd, path = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f)
        az("rest", "--method", "patch", "--url", f"{url}?{API}", "--body", f"@{path}")
    finally:
        os.remove(path)

    # Env vars read secrets at start-up, so restart the app. (Express environments don't
    # support revision restart, only stop/start.)
    az("rest", "--method", "post", "--url", f"{url}/stop?{API}")
    az("rest", "--method", "post", "--url", f"{url}/start?{API}")
    print(f"Updated {SECRET!r} on {APP} and restarted it.")


if __name__ == "__main__":
    main()
