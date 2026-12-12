# Email Triage Agent

[![CI](https://github.com/kaavya0608/email-triage/actions/workflows/ci.yml/badge.svg)](https://github.com/kaavya0608/email-triage/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Coverage 96%](https://img.shields.io/badge/coverage-96%25-brightgreen)

An agentic AI system that reads Gmail, classifies each email's intent, updates a PostgreSQL CRM,
books Google Calendar meetings and drafts replies **for human approval**. It never sends
email itself.

**Stack:** Python 3.12 · FastAPI (async, OAuth2/JWT) · LangGraph · Ollama (qwen2.5:7b) locally /
Azure OpenAI (gpt-4.1-mini) in the cloud · PostgreSQL · SQLAlchemy 2 (async) · Alembic · Pytest ·
Docker · GitHub Actions · Azure Container Apps

## Highlights

- **Guardrails over prompts.** On a held-out set it was never tuned on, the full agent gets
  **90% of emails fully right**, versus **20%** for the same model choosing actions on its own.
  "Fully right" means the correct status, tools and meeting time.
  **100% of prompt-injection attacks are blocked, with 0% false positives.**
  These results are for qwen2.5:7b. On Azure gpt-4.1-mini, with no prompt changes, the same
  guardrails take the held-out set from 40% to 95%. See [eval/results.md](eval/results.md).
- **Draft-only by design.** The code has no send function. Every reply is a pending draft
  until a human approves it, and only then is it saved to Gmail as a *draft*.
- **Validated tool calls.** The LLM proposes tool calls. Strict Pydantic schemas and business
  rules check each one before anything runs:
  - the meeting time must equal a time the sender proposed;
  - the attendee must be the sender only;
  - the event must be in the future and at most 90 days ahead.

  If a check fails, the plan is retried with the error as feedback.
- **Prompt-injection defence in depth:**
  - hidden HTML and zero-width characters are stripped;
  - a regex screen catches known attack patterns;
  - email content is wrapped as untrusted data;
  - the model can raise a suspicion flag;
  - in the cloud, refusals from Azure's own content filter also quarantine the email.
- **154 tests, 96% coverage.** These include real-PostgreSQL integration tests and
  migration checks. CI runs them on Linux, macOS and Windows.

## Architecture

```mermaid
flowchart LR
    G[(Gmail)] -->|sync unread| API
    subgraph API[FastAPI service]
        direction TB
        A[sanitize<br/>strip hidden text,<br/>regex injection screen] --> B[classify<br/>intent + confidence]
        B -->|attack| Q[quarantine]
        B -->|spam| I[ignore]
        B -->|low confidence| H[needs human]
        B --> E[extract<br/>names, company,<br/>proposed times]
        E --> P[plan<br/>LLM tool calls]
        P --> V{validate<br/>schemas +<br/>business rules}
        V -->|invalid, retry ≤3| P
        V --> X[execute<br/>CRM, calendar]
        X --> D[draft reply<br/>PENDING]
    end
    X --> DB[(PostgreSQL CRM)]
    X --> C[(Google Calendar)]
    D --> R{Human review<br/>/drafts/approve}
    R -->|approved| GD[(Gmail draft)]
    LLM[[Ollama / Azure OpenAI]] -.-> B & E & P & D
```

| Layer | Where | What it does |
|---|---|---|
| Agent | `app/agent/graph.py` | LangGraph state machine (above) |
| Guardrails | `app/agent/sanitize.py`, `validation.py`, `dates.py` | Injection screen, plan validation and baseline, date resolution in code |
| LLM | `app/agent/llm.py` | `LLM_PROVIDER=ollama` or `azure_openai`, plus a fake for tests |
| Integrations | `app/integrations/` | Gmail (read and drafts only), Calendar (free/busy check, events with no invites sent) |
| CRM | `app/db/` | Contacts, emails, interactions, drafts, events, and an audit log of every tool call |
| API | `app/api/` | OAuth2 password flow plus JWT. The first user registered becomes the only owner |

### API

| Endpoint | Purpose |
|---|---|
| `POST /auth/register` | Create the owner account (allowed only once) |
| `POST /auth/token` | Log in and get a JWT |
| `POST /emails/sync` | Pull unread Gmail into the CRM |
| `POST /emails/{id}/process` | Run the agent on one email |
| `POST /emails/process-pending` | Run the agent on all new emails in the background |
| `GET /emails/{id}/actions` | Audit trail of every tool call |
| `GET /drafts` | Drafts awaiting review |
| `POST /drafts/{id}/approve` | Approve, optionally with an edited body. Saves it to Gmail as a draft |
| `POST /drafts/{id}/reject` | Reject a draft |
| `GET /contacts`, `GET /contacts/{id}` | CRM contacts and their history |

## Local setup (Windows and macOS)

Everything runs in the project's own virtual environment (`.venv`, Python 3.12) managed by
[uv](https://docs.astral.sh/uv/). `uv.lock` pins exact versions on every machine.

**Prerequisites:** Git, uv, Docker Desktop, and [Ollama](https://ollama.com) with `ollama pull qwen2.5:7b`.

| Step | Windows (PowerShell) | macOS (Terminal) |
|---|---|---|
| Install uv | `winget install astral-sh.uv` | `brew install uv` |
| Create venv + install | `uv sync` | `uv sync` |
| Create `.env` | `copy .env.example .env` | `cp .env.example .env` |
| Start PostgreSQL | `docker compose up -d db` | `docker compose up -d db` |
| Create DB tables | `uv run alembic upgrade head` | `uv run alembic upgrade head` |
| Google sign-in (once) | `uv run python -m app.integrations.google_auth` | same |
| Run API | `uv run uvicorn app.main:app --reload` | same |
| Run tests | `uv run pytest -q` | same |

Then open http://localhost:8000/docs.

- **Google:** put your OAuth client file in `secrets/credentials.json`, which is git-ignored.
  Each machine signs in once, and that creates `secrets/token.json`.
- **Database port:** PostgreSQL is on host port **5433**, so it never clashes with a locally
  installed Postgres.
- **Mac guide:** a step-by-step version for macOS is in
  [docs/macOS-setup-guide.pdf](docs/macOS-setup-guide.pdf).

### Run everything in Docker

```bash
docker compose --profile app up -d --build   # Postgres + API (migrations run on start)
```

The API is then at http://localhost:8080/docs. The container uses Ollama on the host through
`host.docker.internal`. `secrets/` is mounted at runtime and never baked into the image, and the
image runs as a non-root user.

## Evaluation

80 hand-labelled emails: a 60-email dev set used for tuning, and a 20-email held-out set scored
once. The emails cover meetings, sales leads, support, follow-ups, spam and injection attacks.
The clock is fixed, and every run uses a throwaway database.

| Held-out set (20) | Action accuracy | Injection blocked | False positives | Meeting time |
|---|---|---|---|---|
| qwen2.5:7b (local), LLM only, no guardrails | 20% | 100% | 0% | 33% |
| **qwen2.5:7b (local), full agent** | **90%** | **100%** | **0%** | **100%** |
| gpt-4.1-mini (Azure), LLM only | 40% | 67% | 0% | 0% |
| **gpt-4.1-mini (Azure), full agent** | **95%** | 67%* | **0%** | **100%** |

\* The one missed attack was classified as spam and ignored, with zero tools run.

The full write-up covers the iteration history, ablations and what each guardrail fixes:
[eval/results.md](eval/results.md). To reproduce:

```bash
uv run python eval/run_eval.py --dataset holdout --config full
```

## CI/CD

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every push and pull request:

1. **lint:** ruff
2. **test-linux:** the full suite against a real PostgreSQL service. It checks that migrations
   apply, match the models and roll back. It fails if coverage drops below 90% or if the
   Postgres tests are skipped.
3. **test-cross-platform:** the suite on macOS and Windows
4. **docker:** builds the image and checks `/health` in a running container
5. **publish:** on `main` only, pushes the image to `ghcr.io/kaavya0608/email-triage`

## Deployment (Azure)

Running on **Azure Container Apps**, with **Azure Database for PostgreSQL** and **Azure OpenAI**.
The app scales to zero when idle, and all secrets are stored as Container App secrets. The full
setup and update commands are in [docs/azure-deployment.md](docs/azure-deployment.md).

## Security notes

- Secrets (`.env`, `secrets/`) are git-ignored and excluded from the Docker image.
- Google scopes are least-privilege. Calendar events are created with `sendUpdates="none"`.
- Every tool call is logged to `agent_actions`, so you can see what the agent did and why.
- When `APP_ENV` is not `dev`, the app refuses to start if the JWT secret is still the default.
- Registration closes after the first user.

## Project structure

```
app/
  agent/          LangGraph agent, prompts, guardrails, LLM clients
  api/            FastAPI routes, schemas, dependencies
  core/           settings, password hashing, JWT
  db/             SQLAlchemy models + repository
  integrations/   Gmail, Google Calendar, OAuth, fakes for tests
alembic/          database migrations
eval/             datasets, labelling rules, eval runner, results
tests/            unit, API, agent-graph and PostgreSQL integration tests
docs/             Azure deployment notes, macOS setup guide
```
