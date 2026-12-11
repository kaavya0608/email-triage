"""The individual LLM steps. Phase 5 wires these into a LangGraph graph."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.agent import prompts
from app.agent.dates import resolve_day, resolve_time
from app.agent.llm import LLMClient
from app.agent.sanitize import bulk_signals
from app.agent.schemas import (
    ALLOWED_TOOLS,
    Classification,
    Entities,
    ExtractedFacts,
    ProposedTime,
    RawToolCall,
    ReplyDraft,
)
from app.integrations.base import IncomingEmail


async def classify_email(llm: LLMClient, email: IncomingEmail) -> Classification:
    user = prompts.render_email(email)
    signals = bulk_signals(email.sender_email, email.body)
    if signals:
        user = f"Automated-mail signals detected: {', '.join(signals)}.\n\n{user}"
    return await llm.structured(Classification, prompts.CLASSIFY_SYSTEM, user)


async def extract_entities(
    llm: LLMClient, email: IncomingEmail, now: datetime, timezone: str
) -> Entities:
    facts = await llm.structured(
        ExtractedFacts, prompts.extract_system(now, timezone), prompts.render_email(email)
    )
    tz = ZoneInfo(timezone)
    times: list[ProposedTime] = []
    today = now.astimezone(tz).date()
    for slot in facts.proposed_slots:
        day, hm = resolve_day(slot.day, today), resolve_time(slot.time)
        if day is None or hm is None:
            continue  # couldn't understand it -> no booking; reply asks for times
        start = datetime(day.year, day.month, day.day, hm[0], hm[1], tzinfo=tz)
        if start > now:  # drop past times
            times.append(ProposedTime(start=start, duration_minutes=slot.duration_minutes))
    return Entities(contact_name=facts.contact_name, company=facts.company,
                    proposed_times=times, summary=facts.summary)


async def plan_actions(
    llm: LLMClient,
    email: IncomingEmail,
    intent: str,
    entities: Entities,
    errors: list[str] | None = None,
) -> list[RawToolCall]:
    """Offer the model only the tools allowed for this intent."""
    tools = sorted(ALLOWED_TOOLS[intent])
    return await llm.tool_calls(
        tools,
        prompts.PLAN_SYSTEM,
        prompts.plan_user_prompt(email, intent, entities.model_dump_json(), errors),
    )


async def write_reply(
    llm: LLMClient, email: IncomingEmail, key_points: list[str], context: str = ""
) -> ReplyDraft:
    draft = await llm.structured(
        ReplyDraft, prompts.REPLY_SYSTEM, prompts.reply_user_prompt(email, key_points, context)
    )
    if not draft.subject.lower().startswith("re:"):
        draft.subject = f"Re: {email.subject}"
    return draft
