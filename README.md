# Email Triage Agent

An agentic AI system that reads Gmail, classifies each email's intent, updates a PostgreSQL CRM,
creates Google Calendar events and drafts replies **for human approval**. It never sends email itself.

**Stack:** Python 3.12, FastAPI, LangGraph, Ollama (qwen2.5:7b), PostgreSQL, SQLAlchemy (async),
Alembic, Pytest, Docker, GitHub Actions, Azure.

## Local setup (Windows and macOS)

All Python work happens in the project's own virtual environment (`.venv`, Python 3.12), managed by
[uv](https://docs.astral.sh/uv/). `uv.lock` pins exact package versions, so every machine gets the same
environment. `.venv` is per-machine and never committed — each machine runs `uv sync` once.

**Prerequisites (both OSes):** Git, uv, Docker Desktop, Ollama with `ollama pull qwen2.5:7b`.

| Step | Windows (PowerShell) | macOS (Terminal) |
|---|---|---|
| Install uv | `winget install astral-sh.uv` | `brew install uv` |
| Create venv + install | `uv sync` | `uv sync` |
| Create `.env` | `copy .env.example .env` | `cp .env.example .env` |
| Start PostgreSQL | `docker compose up -d db` | `docker compose up -d db` |
| Create DB tables | `uv run alembic upgrade head` | `uv run alembic upgrade head` |
| Activate venv | `.venv\Scripts\activate` | `source .venv/bin/activate` |
| Run API | `uvicorn app.main:app --reload` | `uvicorn app.main:app --reload` |
| Run tests | `pytest -q` | `pytest -q` |

Without activating, `uv run pytest -q` / `uv run uvicorn app.main:app --reload` work identically on both.

Google credentials go in `secrets/credentials.json` (git-ignored). Each machine needs its own copy of
`credentials.json` and does its own Google sign-in (creating its own `secrets/token.json`).

PostgreSQL is exposed on host port **5433** (not 5432) so it never clashes with a Postgres
installed directly on the machine.

### Cross-platform rules for this codebase
- Paths in code use `pathlib.Path` and forward slashes — never `C:\...` or `\\`.
- No OS-specific shell scripts; tasks are Python or `uv run` commands.
- `.gitattributes` keeps LF line endings in git.
- Docker images are multi-arch (`postgres:16-alpine` runs natively on Apple Silicon).
- CI runs the test suite on Linux, macOS and Windows.

## Run everything in Docker

```powershell
docker compose --profile app up -d --build   # Postgres + API (migrations run on start)
```

API: http://localhost:8080/docs. The container talks to Ollama on your machine
(`host.docker.internal:11434`). `secrets/` is mounted at runtime and never baked into the image.
The image runs as a non-root user and includes a health check.

## CI (GitHub Actions)

`.github/workflows/ci.yml` runs on every push and pull request:

1. **lint**: `ruff`
2. **test-linux**: full suite with a real PostgreSQL service. It checks that migrations
   apply, match the models and roll back. It fails if coverage drops below 90% or if the
   Postgres tests are skipped.
3. **test-cross-platform**: the same suite on **macOS** and **Windows**
4. **docker**: builds the image and smoke-tests `/health` in a running container

## Roadmap

- [x] Phase 1 – Project skeleton (FastAPI, config, venv, docker-compose, first test)
- [x] Phase 2 – Database / CRM models + Alembic migrations
- [x] Phase 3 – Gmail + Google Calendar integrations (OAuth, drafts only)
- [x] Phase 4 – LLM layer (Ollama, intents, tool schemas)
- [x] Phase 5 – LangGraph agent (sanitize → classify → extract → plan → validate → execute → draft → review)
- [x] Phase 6 – REST API with OAuth2/JWT
- [x] Phase 7 – 148 pytest tests (96% coverage), incl. real-Postgres integration tests
- [x] Phase 8 – 60-email labelled eval set + 20-email held-out set ([results](eval/results.md))
- [x] Phase 9 – Dockerfile + GitHub Actions CI (Linux + Postgres, macOS, Windows, Docker smoke test)
- [ ] Phase 10 – Azure deployment
- [ ] Phase 11 – Docs, demo, final numbers, and `docs/macOS-setup-guide.pdf` (step-by-step guide for running the project on a Mac)
