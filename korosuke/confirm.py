"""Deterministic yes/no for risky actions. Whole-utterance match only, negation wins.

"send" / "yes, send it" / "go ahead"      -> confirm
"no" / "cancel" / "don't send" / "wait"   -> cancel
anything else ("send an email to bob")    -> None (not an answer; treated as a new command)
"""
import re
from typing import Literal

_POLITE = r"(?:please\s+|ok(?:ay)?\s+|yes\s+|yeah\s+|yep\s+|sure\s+|alright\s+)*"
_TAIL = r"(?:\s+(?:it|that|this|now|please|the\s+(?:e-?mail|mail|message|draft)))*"
_CONFIRM = re.compile(
    rf"^{_POLITE}(?:yes|yeah|yep|yup|sure|ok(?:ay)?|confirm(?:ed)?|send|send\s+away|"
    rf"go\s+ahead(?:\s+and\s+send)?|do\s+it|ship\s+it|looks\s+good(?:\s*,?\s*send)?){_TAIL}$"
)
_CANCEL = re.compile(
    r"\b(no|nope|nah|cancel|stop|wait|hold\s+on|don'?t|do\s+not|never\s*mind|discard|abort|not\s+yet|scrap)\b"
)


def classify_reply(text: str) -> Literal["confirm", "cancel"] | None:
    t = re.sub(r"[^\w\s']", " ", text.lower())
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return None
    if _CANCEL.search(t):
        # only a cancel if the utterance is short / about this draft, not a new command
        return "cancel" if len(t.split()) <= 6 else None
    return "confirm" if _CONFIRM.match(t) else None
