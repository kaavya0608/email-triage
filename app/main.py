from fastapi import FastAPI

from app.api.routes import auth, contacts, drafts, emails
from app.core.config import get_settings

settings = get_settings()

if settings.app_env != "dev" and settings.jwt_secret == "change-me":
    raise RuntimeError("Set a real JWT_SECRET before running outside dev")

app = FastAPI(
    title="Email Triage Agent",
    description=(
        "Reads emails, classifies intent, updates the CRM, creates calendar events "
        "and drafts replies for human approval. Never sends email on its own.\n\n"
        "**Getting started:** `POST /auth/register` (first user only), then click "
        "**Authorize** and log in with your email + password."
    ),
    version="0.1.0",
)

app.include_router(auth.router)
app.include_router(emails.router)
app.include_router(drafts.router)
app.include_router(contacts.router)


@app.get("/health", tags=["meta"])
async def health() -> dict:
    return {"status": "ok", "env": settings.app_env, "model": settings.llm_model_name}
