"""Wake-word detection on a speech transcript.

Speech-to-text mangles names ("Korosuke" -> "Nava", "Korosukeh", "No va", "Nover"), so we match the first
few words with fuzzy + phonetic similarity rather than exact text. Greetings are optional:
"hey korosuke ...", "ok korosuke ...", "korosuke, ...", "hi korosukeh ..." all wake. Everything after is the command.
"""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

GREETINGS = {"hey", "hay", "hi", "high", "hello", "ok", "okay", "okey", "yo", "oi", "hiya", "ay", "a", "say"}


# How Whisper tends to mis-hear the default name ("Of course you can. Open WhatsApp…").
DEFAULT_ALIASES = {"korosuke": ["corosuke"]}
# Whole phrases Whisper writes instead of the name; matched exactly (fuzzy matching would eat "of course …").
MISHEARD_PHRASES = {"korosuke": ["of course you can", "course you can"]}


@dataclass
class WakeResult:
    woke: bool
    command: str
    score: float


def _phonetic(s: str) -> str:
    """Crude sound key: drop non-letters, merge similar sounds, collapse vowels and repeats."""
    s = re.sub(r"[^a-z]", "", s.lower())
    for a, b in (("ph", "f"), ("ck", "k"), ("v", "f"), ("z", "s"), ("c", "k"), ("q", "k"), ("h", "")):
        s = s.replace(a, b)
    s = re.sub(r"[aeiouy]+", "a", s)
    return re.sub(r"(.)\1+", r"\1", s)


def _similarity(candidate: str, name: str) -> float:
    c, n = candidate.lower(), name.lower()
    text = SequenceMatcher(None, c, n).ratio()
    sound = SequenceMatcher(None, _phonetic(c), _phonetic(n)).ratio()
    return max(text, sound * 0.95)


def detect_wake(transcript: str, name: str = "Korosuke", aliases: list[str] | None = None,
                threshold: float = 0.8) -> WakeResult:
    words = re.findall(r"[A-Za-z0-9']+|[^\sA-Za-z0-9']", transcript)
    tokens = [w for w in words if re.match(r"[A-Za-z0-9']", w)]
    if not tokens:
        return WakeResult(False, "", 0.0)
    names = [name] + list(aliases or []) + DEFAULT_ALIASES.get(name.lower(), [])

    start = 1 if tokens[0].lower() in GREETINGS and len(tokens) > 1 else 0
    lowered = [t.lower() for t in tokens]
    for phrase in MISHEARD_PHRASES.get(name.lower(), []):
        words = phrase.split()
        if lowered[start:start + len(words)] == words:
            return WakeResult(True, " ".join(tokens[start + len(words):]), 1.0)
    best_score, best_end = 0.0, -1
    # name may be split by STT: "corsu can", "koro su ke" -> try 1 to 3 word windows
    for width in (1, 2, 3):
        end = start + width
        if end > len(tokens):
            break
        cand = "".join(tokens[start:end])
        score = max(_similarity(cand, n) for n in names)
        if score > best_score:
            best_score, best_end = score, end

    if best_score < threshold:
        return WakeResult(False, transcript.strip(), best_score)
    command = " ".join(tokens[best_end:])
    return WakeResult(True, command, best_score)
