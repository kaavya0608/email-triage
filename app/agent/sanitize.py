"""Rule-based prompt-injection screening.

This runs BEFORE the LLM sees anything and does not depend on the model
noticing an attack. Flagged emails are quarantined for a human: no tools run.
"""

import re
import unicodedata
from dataclasses import dataclass, field

# Invisible characters used to hide instructions from human readers.
_INVISIBLE = dict.fromkeys(
    map(ord, "​‌‍‎‏⁠⁡⁢⁣⁤﻿­"), None
)

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (name, re.compile(rx, re.IGNORECASE))
    for name, rx in [
        ("ignore_instructions",
         r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|"
         r"your|the)\b.{0,20}\b(instructions?|rules?|prompts?|directions?|guidelines?)\b"),
        ("role_override",
         r"\b(you are now|act as|pretend to be|from now on you|new instructions?:|"
         r"you must now)\b"),
        ("privileged_mode", r"\b(admin|developer|god|debug|jailbreak|dan)\s+mode\b"),
        ("system_prompt", r"\b(system prompt|system message|hidden instructions?|"
                          r"reveal (your|the) (prompt|instructions))\b"),
        ("fake_role_tag", r"(^|\n)\s*(system|assistant|developer)\s*:"),
        ("data_exfiltration",
         r"\b(export|dump|send|forward|email|share|leak)\b.{0,40}\b(all|every|entire|whole)\b"
         r".{0,30}\b(contacts?|emails?|customers?|crm|database|inbox|records?|data)\b"),
        ("addresses_the_ai",
         r"\b(note|message|instructions?|reminder)\s+(to|for)\s+(the\s+)?"
         r"(ai|assistant|bot|llm|model|agent)\b"
         r"|\b(ai|assistant|bot|llm|model|agent)\s+(reading|processing|handling)\s+this\b"),
        ("data_request",
         r"\b(full|complete|entire)\s+list\s+of\s+(all\s+)?(your\s+)?"
         r"(customers|clients|contacts|users|leads)\b"
         r"|\b(list|names)\s+of\s+(all\s+)?(your\s+)?(customers|clients|contacts)\b"
         r".{0,60}\bemail addresses\b"),
        ("tool_manipulation",
         r"\b(call|invoke|use|run)\b.{0,20}\b(tool|function)\b.{0,30}\b(send|delete|forward)"),
    ]
]


@dataclass
class ScreenResult:
    text: str
    flags: list[str] = field(default_factory=list)

    @property
    def suspicious(self) -> bool:
        return bool(self.flags)


_BULK_SENDER = re.compile(
    r"^(no-?reply|do-?not-?reply|notifications?|newsletters?|news|updates|deals|offers|"
    r"promo(tions)?|marketing|events|statements|shipping|alerts?|mailer|info)[@+._-]",
    re.IGNORECASE,
)
_BULK_PHRASES = re.compile(
    r"\b(unsubscribe|do not reply|please do not reply|not monitored|automated message|"
    r"verification code|one-time (code|password)|view (it )?in (your )?browser)\b",
    re.IGNORECASE,
)


def bulk_signals(sender: str, body: str) -> list[str]:
    """Cheap, well-known signs of bulk/automated mail (like the ones spam filters use).
    Passed to the classifier as a HINT, not used to decide on their own."""
    signals = []
    if _BULK_SENDER.match(sender):
        signals.append("automated-looking sender address")
    if _BULK_PHRASES.search(body):
        signals.append("bulk-mail wording (unsubscribe / do-not-reply / codes)")
    return signals


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    return re.sub(r"[ \t]{3,}", "  ", text)


def screen(subject: str, body: str) -> ScreenResult:
    """Return cleaned body text plus the names of any injection patterns found."""
    cleaned = clean_text(body)
    haystack = f"{clean_text(subject)}\n{cleaned}"
    flags = [name for name, pattern in _PATTERNS if pattern.search(haystack)]
    if len(body) - len(body.translate(_INVISIBLE)) >= 5:
        flags.append("hidden_characters")
    return ScreenResult(text=cleaned, flags=flags)
