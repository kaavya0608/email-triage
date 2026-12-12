"""Build docs/macOS-setup-guide.pdf.

    uv run --with reportlab python docs/build_macos_guide.py
"""

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

OUT = Path(__file__).resolve().parent / "macOS-setup-guide.pdf"
REPO = "https://github.com/kaavya0608/email-triage"
ACCENT = colors.HexColor("#2457A6")

ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=ss["Heading1"], textColor=ACCENT, spaceBefore=10, spaceAfter=6)
H2 = ParagraphStyle("H2", parent=ss["Heading2"], textColor=ACCENT, spaceBefore=10, spaceAfter=4)
BODY = ParagraphStyle("Body", parent=ss["BodyText"], fontSize=10, leading=14, spaceAfter=4)
NOTE = ParagraphStyle("Note", parent=BODY, backColor=colors.HexColor("#FFF6DD"),
                      borderColor=colors.HexColor("#E8C65A"), borderWidth=0.6, borderPadding=6,
                      spaceBefore=6, spaceAfter=10)
CODE = ParagraphStyle("Code", fontName="Courier", fontSize=7.9, leading=11)
TITLE = ParagraphStyle("Title", parent=ss["Title"], textColor=ACCENT, fontSize=24, leading=30)
SUB = ParagraphStyle("Sub", parent=BODY, alignment=TA_CENTER, fontSize=11, textColor=colors.grey)

story: list = []


def h1(t): story.append(Paragraph(t, H1))
def h2(t): story.append(Paragraph(t, H2))
def p(t): story.append(Paragraph(t, BODY))
def note(t): story.append(Paragraph(t, NOTE))
def code(t):
    box = Table([[Preformatted(t.strip("\n"), CODE)]], colWidths=[174 * mm])
    box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#EEF1F5")),
        ("LINEBEFORE", (0, 0), (0, -1), 2.5, ACCENT),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(box)
    story.append(Spacer(1, 7))


def table(rows, widths):
    t = Table(rows, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), ACCENT),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9D1DC")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9FC")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(t)
    story.append(Spacer(1, 8))


def cell(t):
    return Paragraph(t, ParagraphStyle("cell", parent=BODY, fontSize=9, leading=12, spaceAfter=0))


# ---------------------------------------------------------------- cover
story += [Spacer(1, 40 * mm), Paragraph("Email Triage Agent", TITLE),
          Paragraph("Setup guide for macOS", SUB), Spacer(1, 6 * mm),
          Paragraph(f"Repository: {REPO}", SUB), Spacer(1, 18 * mm)]
p("This guide takes you from a fresh Mac to the agent running locally: it reads your Gmail, "
  "classifies each email, updates the CRM, books calendar meetings and drafts replies for you "
  "to approve. It never sends email itself.")
p("It works on Apple Silicon (M1-M4) and Intel Macs. Plan for about <b>45 minutes</b>, most of "
  "it downloads. Every command goes in the <b>Terminal</b> app (Cmd+Space, type Terminal).")
table([
    ["Part", "What you get", "Time"],
    ["1. Install tools", "Homebrew, Git, uv, Docker Desktop, Ollama + model", "20 min"],
    ["2. Get the code", "Repo cloned, Python environment created", "5 min"],
    ["3. Database", "PostgreSQL in Docker with the CRM tables", "3 min"],
    ["4. Google access", "Gmail + Calendar sign-in", "10 min"],
    ["5. Run it", "API at localhost:8000/docs, first emails processed", "5 min"],
    ["6. Tests, Docker, eval", "Optional checks", "5 min"],
], [42 * mm, 100 * mm, 20 * mm])
note("<b>Copying commands:</b> copy each grey box exactly. Lines starting with # are comments; "
     "you can paste them too, Terminal ignores them.")
story.append(PageBreak())

# ---------------------------------------------------------------- 1
h1("1. Install the tools")
h2("1.1 Homebrew (the Mac package manager)")
p("Skip this if <font name='Courier'>brew --version</font> already prints a version.")
code('/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"')
p("It asks for your Mac login password (nothing shows while you type; that is normal). When it "
  "finishes it prints <b>Next steps</b> with two commands that add brew to your PATH. "
  "<b>Run those two commands</b>, then close Terminal and open a new window.")
h2("1.2 Git and uv")
code("brew install git uv\ngit --version\nuv --version")
p("<b>uv</b> manages Python for this project. You do <b>not</b> need to install Python yourself: "
  "uv downloads Python 3.12 just for this project.")
h2("1.3 Docker Desktop")
code("brew install --cask docker")
p("Open <b>Docker</b> from Applications once, accept the terms, and wait until the whale icon in "
  "the menu bar stops animating. Docker must be running whenever you use the project.")
h2("1.4 Ollama and the AI model")
code("brew install --cask ollama\nopen -a Ollama\nollama pull qwen2.5:7b      # about 4.7 GB\nollama run qwen2.5:7b \"Say hi in 3 words\"")
p("If the last command answers, the local model works. On a Mac with 8 GB RAM it runs but slowly "
  "(around 30-60 seconds per email); 16 GB or more is comfortable.")
story.append(PageBreak())

# ---------------------------------------------------------------- 2
h1("2. Get the code")
code(f"mkdir -p ~/Projects && cd ~/Projects\ngit clone {REPO}.git\ncd email-triage\nuv sync")
p("<font name='Courier'>uv sync</font> creates the project's own virtual environment in "
  "<font name='Courier'>.venv</font> with the exact package versions from "
  "<font name='Courier'>uv.lock</font>. Run it again whenever you pull new code.")
h2("2.1 Create your .env file")
code("cp .env.example .env\nuv run python -c \"import secrets; print(secrets.token_hex(32))\"")
p("Open <font name='Courier'>.env</font> in VS Code (<font name='Courier'>code .env</font>) or "
  "TextEdit, and replace <font name='Courier'>JWT_SECRET=change-me</font> with the long random "
  "string you just printed. Leave everything else as it is.")
note("<b>.env and the secrets/ folder are never committed</b> (they are in .gitignore). "
     "Never paste their contents into chats, issues or screenshots.")
h2("2.2 Git identity (so commits count on your GitHub)")
p("Use the private no-reply address from GitHub Settings > Emails:")
code('git config user.name "Kaavya Vadlamudi"\ngit config user.email "198942689+kaavya0608@users.noreply.github.com"')

# ---------------------------------------------------------------- 3
h1("3. Start the database")
code("docker compose up -d db\nuv run alembic upgrade head")
p("The first command starts PostgreSQL 16 in Docker. The second creates the CRM tables. You should "
  "see <font name='Courier'>Running upgrade  -&gt; cbdc90ee1f24, initial crm schema</font>.")
note("The database listens on port <b>5433</b> (not the usual 5432), so it never clashes with a "
     "Postgres installed directly on the Mac. Your data lives in a Docker volume and survives "
     "restarts. <font name='Courier'>docker compose down</font> stops it; adding "
     "<font name='Courier'>-v</font> would delete the data.")
story.append(PageBreak())

# ---------------------------------------------------------------- 4
h1("4. Connect Google (Gmail + Calendar)")
p("The agent needs an OAuth client file, <font name='Courier'>credentials.json</font>, from Google "
  "Cloud. There are two options:")
table([
    ["Option", "What to do"],
    [cell("<b>A. Use the existing Google Cloud project</b> (quickest)"),
     cell("Ask Tiyasha to (1) add your Gmail address under <i>OAuth consent screen > Test users</i>, "
          "and (2) send you <font name='Courier'>credentials.json</font> privately (not by "
          "email/chat in plain text if possible, e.g. a shared password manager).")],
    [cell("<b>B. Create your own project</b>"),
     cell("console.cloud.google.com > New project > enable <b>Gmail API</b> and <b>Google Calendar "
          "API</b> > OAuth consent screen (External, add yourself as a test user) > Credentials > "
          "Create OAuth client ID > <b>Desktop app</b> > Download JSON.")],
], [52 * mm, 110 * mm])
p("Put the file in the project's <font name='Courier'>secrets</font> folder, named exactly "
  "<font name='Courier'>credentials.json</font>:")
code("mkdir -p secrets\nmv ~/Downloads/client_secret_*.json secrets/credentials.json\nuv run python -m app.integrations.google_auth")
p("A browser opens. Choose your Google account. Google warns that the app isn't verified, because "
  "it is in testing mode. Click <b>Continue</b>, tick all the permissions, and click "
  "<b>Continue</b> again. The terminal then prints your Gmail address and saves "
  "<font name='Courier'>secrets/token.json</font>.")
p("Check that Gmail and Calendar both work. This check only reads; it changes nothing:")
code("uv run python -m app.integrations.smoke")
note("<b>Error 403 access_denied</b> means your Gmail address is not listed as a test user yet. "
     "<b>Calendar API has not been used</b> means you need to enable the Google Calendar API in the "
     "project. The sign-in expires about <b>every 7 days</b> while the app is in testing mode. "
     "When that happens, run the <font name='Courier'>google_auth</font> command above again.")
story.append(PageBreak())

# ---------------------------------------------------------------- 5
h1("5. Run the agent")
code("uv run uvicorn app.main:app --reload")
p("Leave this running and open <b>http://localhost:8000/docs</b>. This page lets you call every "
  "endpoint from the browser. Work through it in this order:")
table([
    ["#", "Endpoint", "What to enter / what happens"],
    ["1", "POST /auth/register", cell("Any email and a password (8+ chars). Only the <b>first</b> "
                                      "registration is allowed; it becomes the owner.")],
    ["2", "Authorize (top right)", cell("Same email as username, same password > Authorize. The "
                                        "padlocks close.")],
    ["3", "POST /emails/sync", cell("Pulls unread mail from the last 7 days into the CRM. Read-only "
                                    "on Gmail.")],
    ["4", "GET /emails", cell("Lists them with an <font name='Courier'>id</font>.")],
    ["5", "POST /emails/{id}/process", cell("Runs the agent on one email. A meeting request with a "
                                            "time books a <b>real</b> calendar event (no invite is "
                                            "sent) and creates a pending reply.")],
    ["6", "GET /drafts", cell("Replies waiting for you.")],
    ["7", "POST /drafts/{id}/approve", cell("Saves the reply to Gmail as a <b>draft</b>. You can "
                                            "edit the body first. Nothing is ever sent "
                                            "automatically.")],
    ["8", "GET /emails/{id}/actions", cell("Audit trail of every tool the agent ran.")],
], [8 * mm, 46 * mm, 108 * mm])
p("Stop the server with <b>Ctrl+C</b>.")
note("Tip: send yourself a test email first, for example <i>\"Can we meet Tuesday at 3pm to discuss "
     "pricing?\"</i>, so you can watch a meeting being booked without touching real "
     "conversations.")

# ---------------------------------------------------------------- 6
h1("6. Optional checks")
h2("Tests")
code("uv run pytest -q                       # ~154 tests, about 20 s\nuv run pytest -q -m postgres           # real-PostgreSQL integration tests")
p("The PostgreSQL tests need a <font name='Courier'>triage_test</font> database. Create it once:")
code("docker exec triage-db createdb -U triage triage_test")
h2("Everything in Docker")
code("docker compose --profile app up -d --build\n# API on http://localhost:8080/docs (talks to Ollama on your Mac)\ndocker compose --profile app down")
h2("Evaluation")
code("uv run python eval/run_eval.py --dataset holdout --config full\nuv run python eval/run_eval.py --dataset holdout --config llm_only")
p("Results are saved in <font name='Courier'>eval/results/</font>. The full write-up is in "
  "<font name='Courier'>eval/results.md</font>.")
story.append(PageBreak())

# ---------------------------------------------------------------- daily + troubleshooting
h1("Everyday use")
code("cd ~/Projects/email-triage\ngit pull && uv sync            # get the latest code\nopen -a Docker && open -a Ollama\ndocker compose up -d db\nuv run alembic upgrade head    # applies any new migrations\nuv run uvicorn app.main:app --reload")
p("Every push to GitHub runs the tests on Linux, macOS and Windows. To see the results, open the "
  "<b>Actions</b> tab of the repository.")

h1("Troubleshooting")
rows = [["Symptom", "Fix"]]
for a, b in [
    ("zsh: command not found: brew / uv",
     "Run the two 'Next steps' commands Homebrew printed, then open a new Terminal window."),
    ("Cannot connect to the Docker daemon", "Open Docker Desktop and wait for it to finish starting."),
    ("alembic: connection refused on port 5433",
     "Start the database with <font name='Courier'>docker compose up -d db</font>, then wait about "
     "5 seconds."),
    ("Port 5433 already in use",
     "Something else is using it. Run <font name='Courier'>lsof -i :5433</font> to see what, or "
     "change the port in docker-compose.yml and in .env."),
    ("LLM error: connection refused (11434)",
     "Ollama isn't running. Run <font name='Courier'>open -a Ollama</font>."),
    ("Very slow processing", "Close heavy apps. 8 GB Macs are slow with a 7B model."),
    ("503 'Google unavailable' from the API",
     "No valid token. Run <font name='Courier'>uv run python -m app.integrations.google_auth</font>."),
    ("Google 403 access_denied", "Your Gmail address is not a test user on the OAuth consent screen."),
    ("403 on /auth/register", "An owner already exists. Log in with that account instead."),
    ("uv sync fails after git pull",
     "Run <font name='Courier'>uv sync --reinstall</font>. If that fails, delete "
     "<font name='Courier'>.venv</font> and run uv sync again."),
]:
    rows.append([cell(a), cell(b)])
table(rows, [62 * mm, 100 * mm])

h1("The cloud version (Azure)")
p("A deployed copy runs on Azure Container Apps with Azure OpenAI and Azure PostgreSQL. Operating "
  "it requires access to the Azure subscription that hosts it. The commands for deploying, "
  "refreshing the Gmail token, pausing the database and deleting everything are in "
  "<font name='Courier'>docs/azure-deployment.md</font>.")
story.append(KeepTogether([Spacer(1, 4), Paragraph(
    "Security reminders: never commit <font name='Courier'>.env</font> or "
    "<font name='Courier'>secrets/</font>. Never share the token file. The agent only creates "
    "drafts, so check each draft before you send it from Gmail.", NOTE)]))


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.grey)
    canvas.drawString(18 * mm, 10 * mm, "Email Triage Agent - macOS setup guide")
    canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
    canvas.restoreState()


SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                  topMargin=16 * mm, bottomMargin=18 * mm,
                  title="Email Triage Agent - macOS setup guide",
                  author="Kaavya Vadlamudi").build(story, onFirstPage=footer, onLaterPages=footer)
print(f"wrote {OUT}")
