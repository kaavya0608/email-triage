"""Business-rule validation of the LLM's tool plan.

Schema checks (types, allowlist) live in schemas.validate_tool_call. This module
adds rules that need context: who sent the email, what times they proposed,
and what time it is now.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.agent.schemas import (  # noqa: I001
    CreateCalendarEventArgs,
    DraftReplyArgs,
    Entities,
    LogInteractionArgs,
    RawToolCall,
    ToolValidationError,
    UpsertContactArgs,
    ValidatedToolCall,
    validate_tool_call,
)

MAX_EVENT_AHEAD = timedelta(days=90)
TIME_MATCH_TOLERANCE = timedelta(minutes=1)
REPLY_INTENTS = {"meeting_request", "sales_lead", "support_issue", "follow_up", "other"}
PERSON_INTENTS = REPLY_INTENTS

# Execution order: the contact must exist before we log against it.
_ORDER = ["upsert_contact", "log_interaction", "create_calendar_event", "draft_reply",
          "no_action"]


@dataclass
class PlanCheck:
    valid: list[ValidatedToolCall] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def check_plan(
    raw_calls: list[RawToolCall],
    *,
    intent: str,
    sender: str,
    entities: Entities,
    now: datetime,
) -> PlanCheck:
    result = PlanCheck()
    seen: set[str] = set()
    sender = sender.lower()

    for raw in raw_calls:
        try:
            call = validate_tool_call(raw, intent)
            _check_rules(call, sender=sender, entities=entities, now=now)
        except ToolValidationError as exc:
            result.errors.append(str(exc))
            continue
        if call.name in seen:  # one of each tool per email is enough
            continue
        seen.add(call.name)
        result.valid.append(call)

    if "no_action" in seen and len(seen) > 1:
        result.valid = [c for c in result.valid if c.name != "no_action"]

    result.valid.sort(key=lambda c: _ORDER.index(c.name))
    return result


def _check_rules(call: ValidatedToolCall, *, sender: str, entities: Entities, now: datetime):
    args = call.args
    if isinstance(args, UpsertContactArgs) and args.email != sender:
        raise ToolValidationError(
            f"upsert_contact must use the sender's address ({sender}), not {args.email}"
        )
    if isinstance(args, CreateCalendarEventArgs):
        if set(args.attendees) != {sender}:
            raise ToolValidationError(
                f"create_calendar_event attendees must be exactly the sender [{sender}]"
            )
        if args.start <= now:
            raise ToolValidationError("create_calendar_event start time is in the past")
        if args.start > now + MAX_EVENT_AHEAD:
            raise ToolValidationError("create_calendar_event is more than 90 days ahead")
        proposed = [t.start for t in entities.proposed_times]
        if not any(abs(args.start - p) <= TIME_MATCH_TOLERANCE for p in proposed):
            raise ToolValidationError(
                "create_calendar_event start must be one of the sender's proposed times: "
                f"{[p.isoformat() for p in proposed] or 'none were proposed'}"
            )


def ensure_baseline(
    plan: list[ValidatedToolCall], *, intent: str, sender: str, entities: Entities
) -> list[ValidatedToolCall]:
    """Guarantee the minimum CRM bookkeeping even if the model forgot it.

    Small local models often call just one tool. These actions are deterministic
    (they don't need judgement), so we add them rather than trust the model.
    """
    if intent not in PERSON_INTENTS:
        return plan
    names = {c.name for c in plan}
    added: list[ValidatedToolCall] = []

    # Fill contact details the model left out, and stop non-sales emails being
    # tagged as leads (seen live: a support request was saved as status "lead").
    for call in plan:
        if isinstance(call.args, UpsertContactArgs):
            call.args.name = call.args.name or entities.contact_name
            call.args.company = call.args.company or entities.company
            if intent == "sales_lead":
                call.args.status = "lead"
            elif call.args.status == "lead":
                call.args.status = None

    # A meeting request with a concrete, already-validated proposed time gets booked
    # even if the model forgot to call the tool (seen live with qwen2.5:7b).
    if (intent == "meeting_request" and "create_calendar_event" not in names
            and entities.proposed_times):
        slot = entities.proposed_times[0]
        who = entities.contact_name or sender
        added.append(ValidatedToolCall(name="create_calendar_event", args=CreateCalendarEventArgs(
            title=f"Meeting with {who}", start=slot.start,
            duration_minutes=slot.duration_minutes, attendees=[sender])))
    if "upsert_contact" not in names:
        added.append(ValidatedToolCall(name="upsert_contact", args=UpsertContactArgs(
            email=sender, name=entities.contact_name, company=entities.company,
            status="lead" if intent == "sales_lead" else None)))
    if "log_interaction" not in names:
        added.append(ValidatedToolCall(name="log_interaction", args=LogInteractionArgs(
            kind="email_received", summary=entities.summary or "Email received")))
    if "draft_reply" not in names and intent in REPLY_INTENTS:
        added.append(ValidatedToolCall(name="draft_reply", args=DraftReplyArgs(
            key_points=[f"Respond to: {entities.summary or 'their email'}"])))
    combined = [c for c in plan if c.name != "no_action"] + added
    combined.sort(key=lambda c: _ORDER.index(c.name))
    return combined
