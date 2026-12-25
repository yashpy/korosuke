"""Compose email: LLM drafts from messy speech, contacts resolve names, a backend opens the draft.

Safety: nothing here ever sends on its own. `compose()` only creates a visible draft and returns a
PendingSend; the router sends only after an explicit spoken/typed "send" (see confirm.py).
"""
import html
import json
import re
import subprocess
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

Runner = Callable[[str], tuple[bool, str]]  # AppleScript source -> (ok, stdout or error)


def run_osascript(script: str) -> tuple[bool, str]:
    p = subprocess.run(["osascript", "-"], input=script, capture_output=True, text=True, timeout=30)
    return (p.returncode == 0, (p.stdout if p.returncode == 0 else p.stderr).strip())


def as_quote(s: str) -> str:
    """AppleScript string literal."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---------------------------------------------------------------- drafting
class EmailDraft(BaseModel):
    recipients: list[str] = Field(default_factory=list,
                                  description="Recipients exactly as the user named them (names or addresses); empty if none")
    subject: str | None = Field(None, description="Short subject line; null if no topic given")
    body: str | None = Field(None, description="Email body text; null if the user gave no content at all")


DRAFT_SYSTEM = """You turn a spoken request into an email. Always fill subject and body.
Rules:
- Write in the same language as the request (English request -> English email).
- Say only what the user asked. Never add reasons, durations, dates, names or promises they did not say.
- 2 to 4 short sentences, friendly and professional. Greeting with the recipient's name or role if known.
- No placeholders in brackets like [Your Name].
- recipients: who to send to, exactly as the user said (e.g. "my professor", "Priya", "bob@x.com").
- {signature}

Example request: "email Sam that the team meeting moved to 3pm"
Example output: {{"recipients": ["Sam"], "subject": "Team meeting moved to 3pm",
"body": "Hi Sam,\n\nQuick heads-up: the team meeting has moved to 3pm.\n\nThanks"}}"""


def signature_line(user_name: str) -> str:
    return (f"End the body with a sign-off line and the name {user_name}." if user_name
            else "End with a short sign-off like 'Thanks' or 'Best', without any name.")


def draft_prompt(user_name: str) -> str:
    return DRAFT_SYSTEM.format(signature=signature_line(user_name))


_INSTRUCTION = re.compile(
    r"\b(?:saying|that|to say|and say|and tell (?:him|her|them)|tell (?:him|her|them)|with|letting (?:him|her|them) know)"
    r"\s+(?P<what>.+)", re.IGNORECASE)


def reply_instruction(text: str) -> str | None:
    """'reply to this email saying I can attend' -> 'I can attend'. None if the user gave no content."""
    m = _INSTRUCTION.search(text)
    return m.group("what").strip(" .") if m and m.group("what").strip(" .") else None


_TO = re.compile(
    r"\b(?:e-?mail|mail|message|note|write|text)\s+(?:(?:an?|the)\s+)?(?:new\s+)?"
    r"(?:(?:e-?mail|mail|message|note)\s+)?(?:to\s+)?(?P<who>.+?)"
    r"(?=\s+(?:saying|that|about|regarding|to\s+\w+|telling|asking|and\s+(?:tell|say|ask|let)|letting|with|re)\b"
    r"|(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bMrs)(?<!\bProf)[.:;!?](?:\s|$)|$)",
    re.IGNORECASE,
)
_NOT_PEOPLE = {"an", "a", "the", "email", "mail", "message", "new", "an email", "a mail", "a message", "a new message",
               "a note", "draft"}


def extract_recipients(text: str) -> list[str]:
    """Deterministic 'who' from requests like 'email my professor that ...', 'send a mail to Priya and Raj about ...'."""
    addresses = EMAIL_RE.findall(text)
    if addresses:
        return list(dict.fromkeys(addresses))
    found: list[str] = []
    for m in _TO.finditer(text):
        who = re.sub(r"^(?:an?\s+)?(?:new\s+)?(?:e-?mail|mail|message|note)\s+(?:to\s+)?", "", m.group("who").strip(),
                     flags=re.IGNORECASE).strip()
        if not who or who.lower() in _NOT_PEOPLE:
            continue
        for part in re.split(r"\s*(?:,|\band\b|&)\s*", who):
            part = part.strip()
            if part and part.lower() not in _NOT_PEOPLE and len(part.split()) <= 4:
                found.append(part)
        if found:
            break
    return list(dict.fromkeys(found))


_NON_LATIN = re.compile(r"[\u0400-\u04FF\u0600-\u06FF\u0900-\u097F\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7AF]")
_FACT_TERMS = re.compile(
    r"\b(?:\d+(?::\d+)?(?:\s?(?:am|pm))?|today|tonight|tomorrow|yesterday|next\s+(?:week|month|monday|tuesday|"
    r"wednesday|thursday|friday|saturday|sunday)|this\s+(?:week|weekend|month)|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday|january|february|march|april|may|june|july|august|september|october|november|december|"
    r"week|weeks|days?|hours?|minutes?)\b",
    re.IGNORECASE,
)


def draft_issues(request: str, d: "EmailDraft") -> list[str]:
    """Deterministic checks on a model draft: wrong script, dates/numbers the user never said."""
    out = f"{d.subject or ''}\n{d.body or ''}"
    issues = []
    if _NON_LATIN.search(out) and not _NON_LATIN.search(request):
        issues.append("Write the subject and body in English.")
    said = {t.lower() for t in _FACT_TERMS.findall(request)}
    invented = sorted({t.lower() for t in _FACT_TERMS.findall(out)} - said)
    if invented:
        issues.append("Remove details the user did not say: " + ", ".join(invented) + ".")
    if not (d.subject and d.body):
        issues.append("Fill in both subject and body.")
    return issues


class ReplyDraft(BaseModel):
    body: str = Field(description="The full reply text, starting with a greeting")


REPLY_SYSTEM = """You write the user's reply to an email. Follow the user's instruction for what to say.
Rules:
- Say only what the instruction says. Never add facts, times, dates or promises that are not in it or in the email.
- Same language as the instruction. 1 to 4 short sentences. Start with a greeting using the sender's first name.
- No placeholders in brackets. No quoted copy of the original email.
- {signature}

Example: email from "Sam Lee" asking "Can you review my slides?", instruction "yes, by tonight"
Output: {{"body": "Hi Sam,\n\nYes, I'll review your slides by tonight.\n\nThanks"}}"""


def subject_from_request(text: str) -> str:
    """Fallback subject from the user's own words: the part after 'saying/that/about'."""
    m = re.search(r"\b(?:saying|that|about|regarding|to say|telling)\s+(.+)", text, re.IGNORECASE)
    words = (m.group(1) if m else text).strip(" .!?").split()
    subj = " ".join(words[:10]) + ("…" if len(words) > 10 else "")
    return subj[:1].upper() + subj[1:] if subj else "(no subject)"


def clean_body(body: str) -> str:
    """Drop bracket placeholders the model sometimes adds ([Your Name], [Date])."""
    body = re.sub(r"\s*\[[^\]\n]{1,40}\]", "", body)
    body = re.sub(r"[ \t]+([,.!?])", r"\1", body)
    lines = [ln.rstrip() for ln in body.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ---------------------------------------------------------------- contacts
class ContactBook:
    """Name -> email. Local ~/.korosuke/contacts.json first, then macOS Contacts (optional)."""

    def __init__(self, path: Path | None = None, use_mac_contacts: bool = True, runner: Runner = run_osascript):
        self.local: dict[str, str] = {}
        if path and path.exists():
            self.local = {k.lower().strip(): v for k, v in json.loads(path.read_text()).items()}
        self.use_mac, self.runner = use_mac_contacts, runner

    def lookup(self, name: str) -> list[str]:
        """All distinct addresses matching `name` (may be 0, 1 or many)."""
        key = re.sub(r"^(my|the)\s+", "", name.lower().strip())
        if EMAIL_RE.fullmatch(key):
            return [key]
        if key in self.local:
            return [self.local[key]]
        if not self.use_mac:
            return []
        script = f'''tell application "Contacts"
  set out to {{}}
  repeat with p in (every person whose name contains {as_quote(key)})
    repeat with e in emails of p
      set end of out to (value of e as text)
    end repeat
  end repeat
  set AppleScript's text item delimiters to linefeed
  return out as text
end tell'''
        ok, out = self.runner(script)
        if not ok:
            return []
        return list(dict.fromkeys(a.strip().lower() for a in out.splitlines() if EMAIL_RE.fullmatch(a.strip())))


@dataclass
class Resolved:
    addresses: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)           # nobody found
    ambiguous: dict[str, list[str]] = field(default_factory=dict)  # several found

    @property
    def complete(self) -> bool:
        return bool(self.addresses) and not self.missing and not self.ambiguous


def resolve_recipients(names: list[str], book: ContactBook) -> Resolved:
    r = Resolved()
    for n in names:
        found = book.lookup(n)
        if len(found) == 1:
            r.addresses.append(found[0])
        elif not found:
            r.missing.append(n)
        else:
            r.ambiguous[n] = found
    r.addresses = list(dict.fromkeys(r.addresses))
    return r


# ---------------------------------------------------------------- backends
class Backend(Protocol):
    name: str
    can_send: bool

    def create(self, to: list[str], subject: str, body: str) -> tuple[bool, str]: ...
    def send(self, handle: str) -> tuple[bool, str]: ...


class OutlookBackend:
    """Microsoft Outlook for Mac (Legacy Outlook; 'New Outlook' has almost no AppleScript)."""

    name, can_send = "Outlook", True

    def __init__(self, runner: Runner = run_osascript):
        self.runner = runner

    @staticmethod
    def create_script(to: list[str], subject: str, body: str) -> str:
        content = html.escape(body).replace("\n", "<br>")
        lines = ['tell application "Microsoft Outlook"',
                 f"  set msg to make new outgoing message with properties {{subject:{as_quote(subject)}, content:{as_quote(content)}}}"]
        lines += [f"  make new to recipient at msg with properties {{email address:{{address:{as_quote(a)}}}}}" for a in to]
        lines += ["  open msg", "  activate", "  return (id of msg) as text", "end tell"]
        return "\n".join(lines)

    @staticmethod
    def send_script(handle: str) -> str:
        if not handle.isdigit():
            raise ValueError("bad Outlook message id")
        return f'tell application "Microsoft Outlook" to send (outgoing message id {handle})'

    def create(self, to, subject, body):
        return self.runner(self.create_script(to, subject, body))

    def send(self, handle):
        return self.runner(self.send_script(handle))


class AppleMailBackend:
    name, can_send = "Mail", True

    def __init__(self, runner: Runner = run_osascript):
        self.runner = runner

    @staticmethod
    def create_script(to: list[str], subject: str, body: str) -> str:
        lines = ['tell application "Mail"',
                 f"  set msg to make new outgoing message with properties {{subject:{as_quote(subject)}, content:{as_quote(body)}, visible:true}}",
                 "  tell msg"]
        lines += [f"    make new to recipient at end of to recipients with properties {{address:{as_quote(a)}}}" for a in to]
        lines += ["  end tell", "  activate", "  return (id of msg) as text", "end tell"]
        return "\n".join(lines)

    @staticmethod
    def send_script(handle: str) -> str:
        if not handle.isdigit():
            raise ValueError("bad Mail message id")
        return (f'tell application "Mail"\n  repeat with m in outgoing messages\n'
                f"    if (id of m) is {handle} then\n      send m\n      return \"sent\"\n    end if\n"
                f'  end repeat\n  error "draft not found (closed?)"\nend tell')

    def create(self, to, subject, body):
        return self.runner(self.create_script(to, subject, body))

    def send(self, handle):
        return self.runner(self.send_script(handle))


class WebComposeBackend:
    """Opens a prefilled compose page in the browser. Korosuke cannot send here: you press Send."""

    can_send = False
    URLS = {
        "outlook_web": ("Outlook on the web", "https://outlook.office.com/mail/deeplink/compose?",
                        {"to": "to", "subject": "subject", "body": "body"}),
        "gmail_web": ("Gmail", "https://mail.google.com/mail/?view=cm&fs=1&",
                      {"to": "to", "subject": "su", "body": "body"}),
    }

    def __init__(self, kind: str = "outlook_web", opener: Callable[[str], None] | None = None):
        self.name, self.base, self.keys = self.URLS[kind]
        self.opener = opener or (lambda url: subprocess.run(["open", url], check=False))

    def url(self, to: list[str], subject: str, body: str) -> str:
        q = {self.keys["to"]: ",".join(to), self.keys["subject"]: subject, self.keys["body"]: body}
        return self.base + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)

    def create(self, to, subject, body):
        u = self.url(to, subject, body)
        self.opener(u)
        return True, u

    def send(self, handle):
        return False, "web drafts are sent by you in the browser"


def pick_backend(choice: str, installed_apps: dict[str, str], runner: Runner = run_osascript) -> Backend:
    choice = choice.lower()
    if choice == "outlook" or (choice == "auto" and "microsoft outlook" in installed_apps):
        return OutlookBackend(runner)
    if choice == "mail":
        return AppleMailBackend(runner)
    if choice in WebComposeBackend.URLS:
        return WebComposeBackend(choice)
    return WebComposeBackend("outlook_web")  # auto without desktop Outlook


# ---------------------------------------------------------------- pending send
@dataclass
class PendingSend:
    backend: Backend
    handle: str
    to: list[str]
    subject: str
    created: float = field(default_factory=time.time)

    def expired(self, timeout_s: float) -> bool:
        return time.time() - self.created > timeout_s


# ---------------------------------------------------------------- composer
class _LLM(Protocol):
    def structured(self, system: str, prompt: str, schema: type[BaseModel]) -> BaseModel | None: ...


def _who(addresses: list[str]) -> str:
    return ", ".join(addresses) if addresses else "no recipient yet"


class EmailComposer:
    def __init__(self, llm: _LLM | None, backend: Backend, book: ContactBook, user_name: str = "",
                 dry_run: bool = False):
        self.llm, self.backend, self.book = llm, backend, book
        self.user_name, self.dry_run = user_name, dry_run
        self.last_issues: list[str] = []
        self.memory = None  # memory.MemoryStore: name + preferences

    def _name(self) -> str:
        return self.user_name or (self.memory.name() if self.memory else "")

    def _with_prefs(self, system: str) -> str:
        prefs = self.memory.preferences() if self.memory else []
        return system + ("\nUser's standing preferences (follow them): " + "; ".join(prefs) if prefs else "")

    def draft(self, text: str) -> EmailDraft | None:
        if self.llm is None:
            return None
        system = self._with_prefs(draft_prompt(self._name()))
        d = self.llm.structured(system, f"Request: {text}", EmailDraft)
        if d is None:
            return None
        issues = draft_issues(text, d)
        if issues:  # one corrective retry; keep whichever draft has fewer problems
            retry = self.llm.structured(system, f"Request: {text}\nFix these problems: {' '.join(issues)}", EmailDraft)
            if retry is not None and len(draft_issues(text, retry)) < len(issues):
                d = retry
        if d.subject and _NON_LATIN.search(d.subject) and not _NON_LATIN.search(text):
            d.subject = subject_from_request(text)
        self.last_issues = draft_issues(text, d)
        rule_based = extract_recipients(text)
        if rule_based:
            d.recipients = rule_based
        d.body = clean_body(d.body or "")
        # Addresses typed/spoken explicitly always win over the model's version.
        explicit = EMAIL_RE.findall(text)
        if explicit:
            d.recipients = [r for r in d.recipients if not EMAIL_RE.search(r) and not any(
                r.lower() in e.lower() for e in explicit)] + explicit
        return d

    def compose(self, text: str):
        """Returns (Result, PendingSend | None). Never sends."""
        from ..schemas import Result

        d = self.draft(text)
        if d is None:
            return Result(ok=False, message="I need the local LLM to write the email, and it didn't answer. "
                                            "Is Ollama running?"), None
        return self.finish(d.recipients, (d.subject or "").strip(), (d.body or "").strip(), self.last_issues)

    def reply(self, original, instruction: str):
        """Draft a reply to an EmailOnScreen. Returns (Result, PendingSend | None). Never sends."""
        from ..schemas import Result

        if self.llm is None:
            return Result(ok=False, message="I need the local LLM to write the reply."), None
        who = original.sender_name or original.sender_address or "the sender"
        prompt = (f"Email from {who}\nSubject: {original.subject or ''}\n{(original.body or '')[:2500]}\n\n"
                  f"User's instruction for the reply: {instruction}")
        system = self._with_prefs(REPLY_SYSTEM.format(signature=signature_line(self._name())))
        allowed = f"{instruction} {original.subject or ''} {original.body or ''}"
        r = self.llm.structured(system, prompt, ReplyDraft)
        if r is None or not r.body:
            return Result(ok=False, message="The model didn't produce a reply. Try again?"), None
        issues = draft_issues(allowed, EmailDraft(subject="x", body=r.body))
        if issues:
            retry = self.llm.structured(system, prompt + "\nFix these problems: " + " ".join(issues), ReplyDraft)
            if retry and retry.body and len(draft_issues(allowed, EmailDraft(subject="x", body=retry.body))) < len(issues):
                r = retry
        subj = (original.subject or "").strip()
        subject = subj if subj.lower().startswith("re:") else (f"Re: {subj}" if subj else "Re:")
        to = [original.sender_address] if original.sender_address else ([original.sender_name] if original.sender_name else [])
        return self.finish(to, subject, clean_body(r.body),
                           draft_issues(allowed, EmailDraft(subject="x", body=r.body)))

    def finish(self, recipients: list[str], subject: str, body: str, issues: list[str]):
        from ..schemas import Result

        r = resolve_recipients(recipients, self.book)
        subject = subject or "(no subject)"
        notes = [f"Check the draft: {i}" for i in issues]
        if r.missing:
            notes.append(f"No address found for {', '.join(r.missing)}; add it in the draft "
                         f"or save it in ~/.korosuke/contacts.json.")
        for n, opts in r.ambiguous.items():
            notes.append(f"Several addresses for {n}: {', '.join(opts)}. Pick one in the draft.")

        backend, handle, fallback_note = self.backend, "dry-run", ""
        if not self.dry_run:
            ok, handle = backend.create(r.addresses, subject, body)
            if not ok and isinstance(backend, OutlookBackend):
                fallback_note = f"Outlook didn't accept the script ({handle[:120]}). Opened Outlook on the web instead."
                backend = WebComposeBackend("outlook_web")
                ok, handle = backend.create(r.addresses, subject, body)
            if not ok:
                return Result(ok=False, message=f"Couldn't create the draft in {backend.name}: {handle}"), None

        pending = None
        if backend.can_send and r.complete:
            pending = PendingSend(backend, handle, r.addresses, subject)
            ask = "Say 'send' to send it, or 'cancel'."
            speak = (f"Draft ready for {', '.join(a.split('@')[0] for a in r.addresses)}, subject {subject}. "
                     + ("Please check it first. " if issues else "") + "Should I send it?")
        elif backend.can_send:
            ask = f"Fix the recipients in {backend.name}, then press Send yourself."
            speak = "Draft is open, but I need you to fill in the recipient."
        else:
            ask = f"Review it in {backend.name} and press Send there yourself."
            speak = f"Draft is open in {backend.name}. Review it and press send."

        prefix = "[dry-run] " if self.dry_run else ""
        msg = "\n".join(filter(None, [
            fallback_note,
            f"{prefix}Draft in {backend.name} → {_who(r.addresses)}",
            f"Subject: {subject}",
            body,
            *notes,
            ask,
        ]))
        return Result(ok=True, message=msg, data={
            "to": r.addresses, "missing": r.missing, "ambiguous": r.ambiguous,
            "subject": subject, "body": body, "backend": backend.name,
            "awaiting_confirmation": pending is not None, "speak": speak, "issues": issues,
        }), pending
