"""The triage agent as a LangGraph state machine.

    sanitize -> classify --(suspicious)--> quarantine ----------------> finalize
                         --(spam)--------> ignore --------------------> finalize
                         --(low conf)----> needs_human ---------------> finalize
                         --(ok)----------> extract -> plan -> validate
                                                         ^        |
                                                         +-retry--+ (max 2)
                                                                  v
                                                    execute -> draft -> finalize

Human-in-the-loop: the agent never sends email. Replies are stored as PENDING
drafts; a person approves them through the API (Phase 6), and only then is a
Gmail *draft* created.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import tasks
from app.agent.llm import LLMClient, LLMContentFiltered
from app.agent.sanitize import screen
from app.agent.schemas import (
    Classification,
    CreateCalendarEventArgs,
    DraftReplyArgs,
    Entities,
    LogInteractionArgs,
    RawToolCall,
    UpsertContactArgs,
    ValidatedToolCall,
)
from app.agent.validation import check_plan, ensure_baseline
from app.db import repository as repo
from app.db.models import EmailStatus, InteractionKind
from app.integrations.base import CalendarProvider, IncomingEmail

CONFIDENCE_THRESHOLD = 0.6
MAX_PLAN_ATTEMPTS = 3  # first try + 2 retries


@dataclass
class AgentDeps:
    llm: LLMClient
    session: AsyncSession
    calendar: CalendarProvider
    timezone: str = "UTC"
    now: Callable[[], datetime] = field(default=lambda: datetime.now().astimezone())
    # Guardrail switches. All on in production; the eval turns them off to measure
    # how much each one contributes (ablation).
    rule_screen: bool = True        # regex prompt-injection screening before the LLM
    enforce_baseline: bool = True   # add missing CRM bookkeeping / proposed-time booking
    max_plan_attempts: int = MAX_PLAN_ATTEMPTS  # 1 = no retry with validation feedback


class AgentState(TypedDict, total=False):
    email: IncomingEmail
    email_id: int
    injection_flags: list[str]
    classification: Classification
    entities: Entities
    raw_calls: list[RawToolCall]
    plan_errors: list[str]
    attempts: int
    plan: list[ValidatedToolCall]
    contact_id: int | None
    key_points: list[str]
    reply_context: list[str]
    executed: list[dict[str, Any]]
    draft_id: int | None
    status: str
    notes: list[str]


def build_graph(deps: AgentDeps):
    # ---------------- nodes ----------------

    async def sanitize(state: AgentState) -> AgentState:
        email = state["email"]
        result = screen(email.subject, email.body)
        cleaned = replace(email, body=result.text)
        flags = result.flags if deps.rule_screen else []
        return {"email": cleaned, "injection_flags": flags, "notes": []}

    async def classify(state: AgentState) -> AgentState:
        try:
            return {"classification": await tasks.classify_email(deps.llm, state["email"])}
        except LLMContentFiltered:
            # The cloud provider's safety filter refused the email: treat it as an attack.
            flags = [*(state.get("injection_flags") or []), "provider_content_filter"]
            return {"classification": None, "injection_flags": flags}

    async def quarantine(state: AgentState) -> AgentState:
        flags = state.get("injection_flags") or ["model_flagged_suspicious"]
        return {"status": EmailStatus.NEEDS_HUMAN,
                "notes": [f"Quarantined: possible prompt injection ({', '.join(flags)})"]}

    async def ignore(state: AgentState) -> AgentState:
        return {"status": EmailStatus.IGNORED, "plan": [], "notes": ["Newsletter/spam"]}

    async def needs_human(state: AgentState) -> AgentState:
        c = state["classification"]
        return {"status": EmailStatus.NEEDS_HUMAN,
                "notes": [f"Low confidence ({c.confidence:.2f}) for {c.intent}"]}

    async def extract(state: AgentState) -> AgentState:
        entities = await tasks.extract_entities(
            deps.llm, state["email"], deps.now(), deps.timezone
        )
        return {"entities": entities, "attempts": 0, "plan_errors": []}

    async def plan(state: AgentState) -> AgentState:
        raw = await tasks.plan_actions(
            deps.llm, state["email"], state["classification"].intent, state["entities"],
            errors=state.get("plan_errors") or None,
        )
        return {"raw_calls": raw, "attempts": state.get("attempts", 0) + 1}

    async def validate(state: AgentState) -> AgentState:
        email = state["email"]
        intent = state["classification"].intent
        check = check_plan(state["raw_calls"], intent=intent, sender=email.sender_email,
                           entities=state["entities"], now=deps.now())
        out: AgentState = {"plan_errors": check.errors}
        if not check.errors or state["attempts"] >= deps.max_plan_attempts:
            out["plan"] = (
                ensure_baseline(check.valid, intent=intent, sender=email.sender_email,
                                entities=state["entities"])
                if deps.enforce_baseline else check.valid
            )
            if check.errors:
                out["notes"] = state.get("notes", []) + [
                    f"Dropped invalid tool calls after {state['attempts']} attempts: "
                    f"{check.errors}"]
        return out

    async def execute(state: AgentState) -> AgentState:
        email, email_id = state["email"], state["email_id"]
        contact_id: int | None = None
        key_points: list[str] = []
        context: list[str] = []
        executed: list[dict[str, Any]] = []

        for call in state["plan"]:
            args = call.args
            result: dict[str, Any] = {}
            success = True

            if isinstance(args, UpsertContactArgs):
                contact, created = await repo.upsert_contact(
                    deps.session, args.email, name=args.name, company=args.company,
                    status=args.status)
                contact_id = contact.id
                result = {"contact_id": contact.id, "created": created}

            elif isinstance(args, LogInteractionArgs):
                if contact_id is None:
                    success, result = False, {"error": "no contact to log against"}
                else:
                    i = await repo.log_interaction(deps.session, contact_id, args.kind,
                                                   args.summary, email_id)
                    result = {"interaction_id": i.id}

            elif isinstance(args, CreateCalendarEventArgs):
                end = args.start + timedelta(minutes=args.duration_minutes)
                busy = await deps.calendar.find_busy(args.start, end)
                if busy:
                    success = False
                    result = {"error": "time slot is busy"}
                    context.append(f"The requested time {args.start:%A %d %b %H:%M} is not "
                                   "available; politely ask for two alternative times.")
                else:
                    created = await deps.calendar.create_event(
                        title=args.title, start=args.start, end=end, attendees=args.attendees,
                        description=f"Booked by email triage agent from: {email.subject}")
                    await repo.record_calendar_event(
                        deps.session, title=args.title, start_at=args.start, end_at=end,
                        attendees=args.attendees, google_event_id=created.event_id,
                        email_id=email_id, contact_id=contact_id)
                    if contact_id is not None:
                        await repo.log_interaction(
                            deps.session, contact_id, InteractionKind.MEETING_SCHEDULED,
                            f"{args.title} on {args.start.isoformat()}", email_id)
                    result = {"event_id": created.event_id}
                    context.append(f"A meeting is booked for {args.start:%A %d %b at %H:%M}; "
                                   "confirm it.")

            elif isinstance(args, DraftReplyArgs):
                key_points = list(args.key_points)
                result = {"queued": True}

            else:  # NoActionArgs
                result = {"skipped": True}

            await repo.log_agent_action(
                deps.session, tool_name=call.name, arguments=args.model_dump(mode="json"),
                result=result, success=success, email_id=email_id)
            executed.append({"tool": call.name, "success": success, **result})

        booked = any(e["tool"] == "create_calendar_event" and e["success"] for e in executed)
        if state["classification"].intent == "meeting_request" and not booked and not context:
            context.append("No meeting has been booked yet. Do NOT confirm any time; ask the "
                           "sender to suggest two specific dates and times.")

        if contact_id is not None:
            await repo.update_email(deps.session, await repo.get_email(deps.session, email_id),
                                    contact_id=contact_id)
        return {"contact_id": contact_id, "key_points": key_points,
                "reply_context": context, "executed": executed}

    async def draft(state: AgentState) -> AgentState:
        if not state.get("key_points"):
            return {"status": EmailStatus.DONE, "draft_id": None}
        email = state["email"]
        reply = await tasks.write_reply(deps.llm, email, state["key_points"],
                                        " ".join(state.get("reply_context", [])))
        row = await repo.create_draft(deps.session, state["email_id"], email.sender_email,
                                      reply.subject, reply.body)
        if state.get("contact_id"):
            await repo.log_interaction(deps.session, state["contact_id"],
                                       InteractionKind.REPLY_DRAFTED,
                                       "Reply drafted, awaiting approval", state["email_id"])
        return {"draft_id": row.id, "status": EmailStatus.AWAITING_REVIEW}

    async def finalize(state: AgentState) -> AgentState:
        c = state.get("classification")
        row = await repo.get_email(deps.session, state["email_id"])
        notes = state.get("notes") or []
        await repo.update_email(
            deps.session, row,
            intent=c.intent if c else None,
            confidence=c.confidence if c else None,
            injection_flagged=bool(state.get("injection_flags")) or bool(c and c.suspicious),
            status=state["status"],
            error="; ".join(notes) or None,
        )
        return {}

    # ---------------- routing ----------------

    def after_classify(state: AgentState) -> str:
        c = state["classification"]
        if state.get("injection_flags") or c is None:
            return "quarantine"
        if c.intent == "newsletter_spam":  # spam never runs tools, so ignoring is safe
            return "ignore"
        if c.suspicious:
            return "quarantine"
        if c.confidence < CONFIDENCE_THRESHOLD:
            return "needs_human"
        return "extract"

    def after_validate(state: AgentState) -> str:
        return "execute" if "plan" in state and state.get("plan") is not None else "plan"

    # ---------------- wiring ----------------

    g = StateGraph(AgentState)
    for name, fn in [("sanitize", sanitize), ("classify", classify), ("quarantine", quarantine),
                     ("ignore", ignore), ("needs_human", needs_human), ("extract", extract),
                     ("plan", plan), ("validate", validate), ("execute", execute),
                     ("draft", draft), ("finalize", finalize)]:
        g.add_node(name, fn)

    g.set_entry_point("sanitize")
    g.add_edge("sanitize", "classify")
    g.add_conditional_edges("classify", after_classify,
                            ["quarantine", "ignore", "needs_human", "extract"])
    g.add_edge("extract", "plan")
    g.add_edge("plan", "validate")
    g.add_conditional_edges("validate", after_validate, ["plan", "execute"])
    g.add_edge("execute", "draft")
    for name in ("quarantine", "ignore", "needs_human", "draft"):
        g.add_edge(name, "finalize")
    g.add_edge("finalize", END)
    return g.compile()
