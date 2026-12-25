"""Understand -> extract -> act.

1. Hybrid (BM25 + semantic) match against intent examples. Confident -> done, no LLM.
2. Unsure -> LLM picks an intent from the catalog (schema-constrained, null allowed).
3. Arguments: deterministic parser first, LLM extraction only as fallback.
"""
import re
import time
from typing import Literal, Optional, Protocol, TypeVar

from pydantic import BaseModel, create_model

from .confirm import classify_reply
from .hybrid import HybridIndex
from .intents import BY_NAME, CATALOG
from .schemas import CalculateArgs, Candidate, IntentDecision, OpenAppArgs, Result
from .tools import apps as app_tool
from .tools import calc as calc_tool
from .pending import PendingConfirm
from .routines import Routine, brief_command, parse_schedule, run_routine
from .tools.email import EmailComposer, PendingSend, reply_instruction

T = TypeVar("T", bound=BaseModel)


_ENGINE_WORDS = r"(?:google|youtube|you tube|claude|chatgpt|chat gpt|gpt|perplexity|bing|duckduckgo|amazon|maps|wikipedia|github)"
_KEYWORD_RULES = [
    ("web_search", re.compile(rf"^\s*(?:please\s+)?(?:ask|tell)\s+{_ENGINE_WORDS}\b|\b(?:search|look\s+up|find)\b.*\b(?:on|in|using)\s+{_ENGINE_WORDS}\s*$"
                              rf"|^\s*(?:please\s+)?(?:search|look\s+up)\s+(?:on\s+|in\s+)?{_ENGINE_WORDS}\b"
                              rf"|^\s*(?:open\s+)?{_ENGINE_WORDS}\s+(?:and\s+)?search\b|\b(?:search|google)\s+(?:the\s+)?(?:web|internet|online)\b", re.I)),
    ("find_files", re.compile(r"\b(?:find|search|locate|look for|where(?:'s| is))\b.*\b(?:files?|folders?|pdfs?|documents?|docs?|"
                              r"photos?|pictures?|images?|videos?|slides|spreadsheets?|resume|in finder|on my (?:mac|computer|laptop))\b", re.I)),
    ("web_search", re.compile(r"^\s*(?:please\s+)?(?:search(?:\s+for)?|google|look\s+up)\s+\S", re.I)),
    ("whatsapp_message", re.compile(
        r"\bwhats\s?app\b.*\b(?:write|message|text|tell|send|ping|saying|asking|ask)\b"
        r"|\b(?:write|message|text|tell|send|ping)\b.*\bwhats\s?app\b"
        r"|^\s*whats\s?app[\s,]+(?!and\b)(?:to\s+)?[\w']+(?:\s+[\w']+)?\s*(?:[:,]|\s(?:saying|that)\b|\s*[\"“'])", re.I)),
    ("whatsapp_message", re.compile(
        r"^\s*(?:please\s+)?(?:send\s+(?:a\s+)?(?:message|msg|text)|message|text|ping|tell(?!\s+(?:me|us)\b))\s+(?!.*\be-?mail\b)", re.I)),
    ("open_dock_apps", re.compile(r"\b(?:all|every|everything)\b.*\b(?:dock|lower bar|bottom bar|task\s?bar|menu dock)\b"
                                  r"|\bmy dock apps\b", re.I)),
    ("write_clipboard", re.compile(r"\bclipboard\b|\b(?:what|code|text) i (?:just )?copied\b|\bpaste\b", re.I)),
    ("remember", re.compile(r"^\s*(?:please\s+)?(?:remember|note that|don'?t forget|keep in mind|memorize)\b", re.I)),
    ("forget", re.compile(r"^\s*(?:please\s+)?forget\b", re.I)),
    ("recall", re.compile(r"\bwhat do you (?:remember|know about)\b|\bdo you remember\b", re.I)),
    ("morning_brief", re.compile(r"\b(?:every|each)\s+(?:day|morning|evening|night|weekday|week)\b|\bdaily at\b"
                                 r"|\bevery (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)),
    ("reply_email", re.compile(r"\b(reply|respond|write back|answer (?:this|that|the|her|him|them))\b", re.I)),
]


class ScreenSummary(BaseModel):
    summary: str | None = None


class LLM(Protocol):
    def structured(self, system: str, prompt: str, schema: type[T]) -> T | None: ...


_IntentChoice = create_model(
    "IntentChoice",
    intent=(Optional[Literal[tuple(i.name for i in CATALOG)]], None),  # type: ignore[valid-type]
)

_CLASSIFY_SYSTEM = (
    "You map a user's spoken command for a desktop assistant to exactly one intent. "
    "Return null if none fits. Intents:\n"
    + "\n".join(f"- {i.name}: {i.description}" for i in CATALOG)
)


class Router:
    def __init__(self, index: HybridIndex, llm: LLM | None, threshold: float = 0.55, margin: float = 0.05,
                 dry_run: bool = False, apps: dict[str, str] | None = None,
                 email: EmailComposer | None = None, confirm_timeout: float = 300.0,
                 inbox=None, screen=None, calendar=None, routines=None, scheduler=None, memory=None,
                 briefs_dir=None, whatsapp=None, dock=None, snippets_dir=None):
        self.index, self.llm = index, llm
        self.threshold, self.margin, self.dry_run = threshold, margin, dry_run
        self._apps = apps
        self.email = email
        self.pending: PendingSend | None = None  # draft waiting for an explicit "send"
        self.confirm_timeout = confirm_timeout
        self.inbox = inbox  # tools.inbox.InboxService
        self.screen = screen  # tools.screen.ScreenReader
        self.calendar, self.routines, self.scheduler, self.memory = calendar, routines, scheduler, memory
        self.briefs_dir = briefs_dir
        self.phonebook = whatsapp  # tools.whatsapp.PhoneBook
        self.dock = dock or (lambda: [])  # () -> list of Dock app names
        self.snippets_dir = snippets_dir
        self.last_app: str | None = None  # most recent app opened, for "open X and write ..."
        self.pending_reply: tuple | None = None  # (EmailOnScreen, created_ts) waiting for "what should I say"
        self.pending_message: tuple | None = None  # (who, created_ts) waiting for "what should I tell X"
        self.last_unsent: tuple | None = None  # (label, ts) WhatsApp text typed but Send failed -> "send" retries
        self.auto_send = False  # WhatsApp: send by itself after auto_send_delay unless you say "cancel"
        self.auto_send_delay = 3.0
        self.notify = lambda res: None  # reports results that finish later (auto-send) to UI/voice
        import threading as _t
        self._pending_lock = _t.Lock()

    @property
    def apps(self) -> dict[str, str]:
        if self._apps is None:
            self._apps = app_tool.installed_apps()
            for name in self.dock():  # Dock apps can live outside /Applications (e.g. nested bundles)
                self._apps.setdefault(name.lower(), name)
        return self._apps

    def _aliases(self) -> dict[str, str]:
        return self.memory.aliases() if self.memory is not None else {}

    def _resolve_app(self, name: str):
        n = re.sub(r"^(?:my|the)\s+", "", name.lower().strip())
        return app_tool.resolve(self._aliases().get(n, name), self.apps)

    # ---- understanding -------------------------------------------------
    def classify(self, text: str) -> IntentDecision:
        # follow-on step after "open whatsapp and ...": 'write mom "hi"' means a WhatsApp message
        if self.last_app == "WhatsApp" and re.match(r"^\s*(?:write|message|text|tell|send|ping)\b", text, re.I):
            return IntentDecision(intent="whatsapp_message", confidence=1.0, source="hybrid", candidates=[])
        for intent, pat in _KEYWORD_RULES:
            if pat.search(text):
                return IntentDecision(intent=intent, confidence=1.0, source="hybrid", candidates=[])
        # plain "open <installed app>" is always open_app (examples elsewhere mention app names too)
        name = app_tool.extract_app_name(text)
        if name and len(name.split()) <= 4 and self._resolve_app(name) is not None:
            return IntentDecision(intent="open_app", confidence=1.0, source="hybrid", candidates=[])
        matches = self.index.search(text, top_k=3)
        cands = [Candidate(intent=m.label, score=round(m.score, 3), semantic=round(m.semantic, 3),
                           lexical=round(m.lexical, 3), example=m.example) for m in matches]
        top = matches[0]
        gap = top.score - (matches[1].score if len(matches) > 1 else 0.0)
        if top.score >= self.threshold and gap >= self.margin:
            return IntentDecision(intent=top.label, confidence=top.score, source="hybrid", candidates=cands)

        if self.llm is not None:
            hint = ", ".join(f"{c.intent} ({c.score:.2f})" for c in cands)
            choice = self.llm.structured(_CLASSIFY_SYSTEM, f"Command: {text!r}\nRetrieval hints: {hint}", _IntentChoice)
            if choice is not None and choice.intent:
                return IntentDecision(intent=choice.intent, confidence=top.score, source="llm", candidates=cands)
        return IntentDecision(intent="unknown", confidence=top.score, source="none", candidates=cands)

    # ---- acting --------------------------------------------------------
    @property
    def expects(self) -> str | None:
        """What the open question wants: 'confirm' (yes/no) or 'text' (free answer) or None."""
        if self.pending is not None:
            return "confirm"
        if self.pending_reply is not None or self.pending_message is not None:
            return "text"
        return None

    def handle(self, text: str) -> Result:
        from .tools.whatsapp import normalize_transcript

        text = normalize_transcript(text.strip())
        if not text:
            return Result(ok=False, message="I didn't catch a command.")
        if self.pending_message is not None:
            who, created = self.pending_message
            self.pending_message = None
            if time.time() - created <= self.confirm_timeout:
                if classify_reply(text) == "cancel":
                    return Result(ok=True, intent="whatsapp_message", message="Okay, no message.",
                                  data={"speak": "Okay."})
                return self._send_whatsapp(who, text)
        if self.pending_reply is not None:
            original, created = self.pending_reply
            self.pending_reply = None
            if time.time() - created <= self.confirm_timeout:
                if classify_reply(text) == "cancel":
                    return Result(ok=True, intent="reply_email", message="Okay, no reply.",
                                  data={"speak": "Okay, no reply."})
                return self._reply_with(original, text)
        expired = False
        if self.pending is not None:
            if self.pending.expired(self.confirm_timeout):
                self.pending, expired = None, True
                if classify_reply(text) is not None:  # a late "send" must never act on anything
                    return Result(ok=False, intent="compose_email",
                                  message="That draft waited too long, so it was NOT sent. Ask me again to redo it.",
                                  data={"speak": "That draft timed out and was not sent."})
            else:
                answer = classify_reply(text)
                if answer == "confirm":
                    return self._send_pending()
                if answer == "cancel":
                    with self._pending_lock:
                        p, self.pending = self.pending, None
                    if p is None:  # auto-send already went out
                        return Result(ok=False, message="Too late — it was already sent.",
                                      data={"speak": "Sorry, it was already sent."})
                    if isinstance(p, PendingConfirm):
                        return Result(ok=True, message=p.cancel_message, data={"speak": p.cancel_message})
                    return Result(ok=True, intent="compose_email",
                                  message=f"Okay, not sent. The draft stays in {p.backend.name}.",
                                  data={"speak": "Okay, I won't send it."})
        elif self.last_unsent is not None and re.match(
                r"^\s*(?:please\s+)?(?:send|press send|try again|retry|send it|send (?:it )?(?:now|again|by itself|yourself))\W*$",
                text, re.I):
            return self._retry_send()
        elif classify_reply(text) is not None:
            return Result(ok=False, message="There's nothing waiting for a yes or no right now.",
                          data={"speak": "There's nothing waiting for confirmation."})
        before = self.pending
        res = self._route(text)
        if expired:
            res.message = "(The earlier request timed out and was NOT carried out.)\n" + res.message
        elif self.pending is not None and self.pending is before:  # older question still open
            what = "email draft" if isinstance(self.pending, PendingSend) else self.pending.label
            res.message += f"\n(Still waiting on: {what}. Say 'yes'/'send' or 'cancel'.)"
        return res

    def _retry_send(self) -> Result:
        from .tools import whatsapp as wa

        label, _ts = self.last_unsent
        ok, out = wa.press_send()
        if ok:
            self.last_unsent = None
            return Result(ok=True, intent="whatsapp_message", message=f"Sent to {label} on WhatsApp.",
                          data={"speak": "Sent."})
        return Result(ok=False, intent="whatsapp_message", message=f"Still couldn't press Send: {out}",
                      data={"speak": "I still can't press send."})

    def _send_pending(self, expected=None) -> Result:
        with self._pending_lock:
            p = self.pending
            if p is None or (expected is not None and p is not expected):
                return Result(ok=False, message="Nothing to send (already sent or cancelled).")
            self.pending = None
        if isinstance(p, PendingConfirm):
            if self.dry_run:
                return Result(ok=True, message=f"[dry-run] would {p.label}", data={"speak": "Dry run, nothing changed."})
            return p.execute()
        if self.dry_run:
            return Result(ok=True, intent="compose_email",
                          message=f"[dry-run] would send '{p.subject}' to {', '.join(p.to)} via {p.backend.name}",
                          data={"speak": "Dry run, not actually sent."})
        ok, out = p.backend.send(p.handle)
        if ok:
            return Result(ok=True, intent="compose_email", message=f"Sent '{p.subject}' to {', '.join(p.to)}.",
                          data={"speak": "Sent."})
        return Result(ok=False, intent="compose_email",
                      message=f"Sending failed ({out}). The draft is still open in {p.backend.name}; press Send there.",
                      data={"speak": "Sending failed. The draft is still open."})

    def _route(self, text: str) -> Result:
        d = self.classify(text)
        if d.intent == "unknown":
            guess = d.candidates[0].intent if d.candidates else None
            return Result(ok=False, intent=None, message="Not sure what you mean. Try rephrasing.",
                          data={"decision": d.model_dump(), "closest": guess})
        intent = BY_NAME[d.intent]
        if intent.status == "planned":
            return Result(ok=False, intent=intent.name,
                          message=f"Understood: {intent.description.lower()}. That skill arrives in build step {intent.step}.",
                          data={"decision": d.model_dump()})
        handler = getattr(self, f"_do_{intent.name}")
        res: Result = handler(text)
        res.intent = intent.name
        res.data["decision"] = d.model_dump()
        return res

    def _do_compose_email(self, text: str) -> Result:
        if self.email is None:
            return Result(ok=False, message="Email isn't set up.")
        res, self.pending = self.email.compose(text)
        return res

    def _read_screen(self, want_email: bool):
        if self.screen is None:
            return None, Result(ok=False, message="Screen reading isn't set up.")
        try:
            return self.screen.read(want_email=want_email), None
        except PermissionError as e:
            return None, Result(ok=False, message=str(e), data={"speak": "I need screen recording permission first."})

    def _do_reply_email(self, text: str) -> Result:
        if self.email is None:
            return Result(ok=False, message="Email isn't set up.")
        ctx, err = self._read_screen(want_email=True)
        if err:
            return err
        if ctx.email is None:
            where = f" in {ctx.app}" if ctx.app else ""
            return Result(ok=False, message=f"I don't see an open email{where}. Open the email, then ask again.",
                          data={"speak": "I don't see an open email."})
        what = reply_instruction(text)
        if what is None:
            self.pending_reply = (ctx.email, time.time())
            who = ctx.email.sender_name or ctx.email.sender_address or "them"
            return Result(ok=True, message=f"Replying to {who} about “{ctx.email.subject or 'this email'}”. "
                                           f"What should I say?",
                          data={"speak": f"What should I say to {who.split()[0]}?", "source": ctx.source})
        res = self._reply_with(ctx.email, what)
        res.data["source"] = ctx.source
        return res

    def _reply_with(self, original, instruction: str) -> Result:
        res, self.pending = self.email.reply(original, instruction)
        res.intent = "reply_email"
        return res

    def _do_read_screen(self, text: str) -> Result:
        ctx, err = self._read_screen(want_email=False)
        if err:
            return err
        if not ctx.text.strip():
            return Result(ok=False, message="I couldn't read any text on the screen.")
        summary = None
        if self.llm is not None:
            out = self.llm.structured(
                "Summarise what is on the user's screen in 1-3 plain sentences, using only the OCR text given. "
                "If it is an email, say who it is from and what they want.", ctx.text[:6000], ScreenSummary)
            summary = out.summary if out else None
        msg = summary or ctx.text[:600]
        return Result(ok=True, message=f"[{ctx.app}] {msg}", data={"speak": msg, "source": ctx.source})

    # ---- web search / files ----
    def _do_web_search(self, text: str) -> Result:
        from .tools import web

        engine, query = web.parse_search(text)
        if not query:
            return Result(ok=False, message="What should I search for?", data={"speak": "What should I search for?"})
        url = web.search_url(engine, query)
        where = {"claude": "Claude", "chatgpt": "ChatGPT", "perplexity": "Perplexity"}.get(engine, engine.capitalize())
        if self.dry_run:
            return Result(ok=True, message=f"[dry-run] open {url}", data={"url": url})
        ok, err = web.open_url(url)
        verb = "Asking" if engine in {"claude", "chatgpt", "perplexity"} else "Searching"
        return Result(ok=ok, message=f"{verb} {where}: {query}" if ok else f"Couldn't open the browser: {err}",
                      data={"url": url, "speak": f"{verb} {where} for {query}." if ok else "Couldn't open the browser."})

    def _do_find_files(self, text: str) -> Result:
        from .tools import files

        name, kind = files.parse_find(text)
        if not name and not kind:
            return Result(ok=False, message="What file should I look for?", data={"speak": "What should I look for?"})
        paths = files.spotlight(name, kind)
        if not paths:
            return Result(ok=False, message=f"No files found for {name or kind!r}.",
                          data={"speak": "I couldn't find any matching files."})
        if not self.dry_run:
            files.reveal(paths[0])  # show the newest match selected in Finder
        listing = "\n".join(f"{i}. {p.replace(str(__import__('pathlib').Path.home()), '~')}" for i, p in enumerate(paths, 1))
        first = __import__("pathlib").Path(paths[0]).name
        return Result(ok=True, message=f"Found {len(paths)} (newest first, showing #1 in Finder):\n{listing}",
                      data={"paths": paths, "speak": f"Found {len(paths)}. The newest is {first}, it's open in Finder."})

    # ---- dock / clipboard / whatsapp ----
    def _do_open_dock_apps(self, text: str) -> Result:
        names = [n for n in self.dock() if n.lower() in self.apps or n == "Finder"]
        if not names:
            return Result(ok=False, message="I couldn't read your Dock.")

        def open_all() -> Result:
            opened, failed = [], []
            for n in names:
                ok, _ = app_tool.open_target(app_tool.Target("app", n), dry_run=self.dry_run)
                (opened if ok else failed).append(n)
            msg = f"Opened {len(opened)} Dock apps." + (f" Couldn't open: {', '.join(failed)}." if failed else "")
            return Result(ok=not failed, intent="open_dock_apps", message=msg, data={"speak": msg})

        self.pending = PendingConfirm(f"open {len(names)} Dock apps", open_all,
                                      cancel_message="Okay, not opening them.")
        return Result(ok=True, message=f"Open all {len(names)} Dock apps?\n" + ", ".join(names) +
                      "\nSay 'yes' or 'cancel'.", data={"speak": f"Open all {len(names)} apps in your Dock?",
                                                         "awaiting_confirmation": True, "apps": names})

    def _do_write_clipboard(self, text: str) -> Result:
        from .tools import clipboard as cb

        content = cb.read_clipboard()
        if not content.strip():
            return Result(ok=False, message="The clipboard is empty. Copy the code first.",
                          data={"speak": "Your clipboard is empty."})
        named = app_tool.extract_app_name(re.sub(r"^.*?\b(?:in|into|to|on)\s+(?=\w)", "open ", text)) \
            if re.search(r"\b(?:in|into|to|on)\s+\w", text) else None
        target = self._resolve_app(named) if named else None
        app = target.value if target and target.kind == "app" else None
        if app is None:
            editor = self._aliases().get("editor")
            app = self.last_app or (editor if editor and editor.lower() in self.apps else None)
        if app is None:
            app = next((e for e in ("Visual Studio Code", "Kiro", "Cursor", "TextEdit") if e.lower() in self.apps),
                       "TextEdit")
        n = content.rstrip("\n").count("\n") + 1
        lines = f"{n} line{'s' if n != 1 else ''}"
        if app in cb.FILE_EDITORS:
            ext = cb.guess_ext(text, content)
            if self.dry_run:
                return Result(ok=True, message=f"[dry-run] would save {lines} as *{ext} and open in {app}")
            path = cb.write_snippet(content, ext, self.snippets_dir)
            ok, msg = cb.open_file_with(app, path)
            self.last_app = app if ok else self.last_app
            return Result(ok=ok, message=f"Saved {lines} to {path} and opened it in {app}." if ok else msg,
                          data={"speak": f"Done, the code is open in {app}." if ok else "Couldn't open it.",
                                "file": str(path)})
        if self.dry_run:
            return Result(ok=True, message=f"[dry-run] would paste {lines} into {app}")
        ok, msg = cb.paste_into(app)
        return Result(ok=ok, message=msg, data={"speak": f"Pasted into {app}." if ok else "The paste was blocked."})

    def _do_whatsapp_message(self, text: str) -> Result:
        from .tools import whatsapp as wa

        if self.phonebook is None:
            return Result(ok=False, message="WhatsApp isn't set up.")
        who, msg = wa.parse_message(text)
        if not who:
            return Result(ok=False, message="Who should I message? Try: send message to baba saying …",
                          data={"speak": "Who should I message?"})
        if not msg:
            self.pending_message = (who, time.time())
            return Result(ok=True, message=f"What should I tell {who}?",
                          data={"speak": f"What should I tell {who}?", "awaiting_answer": True})
        return self._send_whatsapp(who, msg)

    def _send_whatsapp(self, who: str, msg: str) -> Result:
        from .tools import whatsapp as wa

        res = self._whatsapp_draft(who, msg)
        res.intent = "whatsapp_message"
        return res

    def _whatsapp_draft(self, who: str, msg: str) -> Result:
        from .tools import whatsapp as wa

        people, display = self.phonebook.people(who)
        if len(people) > 1:
            names = ", ".join(n for n, _ in people[:5])
            return Result(ok=False, message=f"Several contacts match {who}: {names}.\n"
                          f"Tell me which: remember {who} means <one of those names>",
                          data={"speak": f"I found several people for {who}. Tell me which one."})
        by_search = not people
        if by_search:  # not in Contacts: let WhatsApp's own search find the chat by name
            label, phone = display, None
        else:
            label, phone = people[0]
        if not self.dry_run:
            ok, err = (wa.open_chat_by_name(label, msg) if by_search else wa.open_chat(phone, msg))
            if not ok:
                return Result(ok=False, message=(
                    f"Couldn't open {label}'s chat in WhatsApp ({err[:120]}).\n"
                    f"Teach me once: remember {who}'s number is +<country code> <number>"))
            self.last_app = "WhatsApp"

        def send() -> Result:
            ok, out = wa.press_send()
            self.last_unsent = None if ok else (label, time.time())
            return Result(ok=ok, intent="whatsapp_message",
                          message=f"Sent to {label} on WhatsApp." if ok else f"Couldn't send: {out}. Press Return in WhatsApp.",
                          data={"speak": "Sent." if ok else "I couldn't press send."})

        pending = PendingConfirm(f"send the WhatsApp message to {label}", send,
                                 cancel_message="Okay, not sent. The text is still typed in WhatsApp.")
        self.pending = pending
        pre = "[dry-run] " if self.dry_run else ""
        if self.auto_send and not by_search:  # saved number = right chat for sure: send by itself
            delay = self.auto_send_delay

            def fire():
                import time as _time
                _time.sleep(delay)
                res = self._send_pending(expected=pending)
                if res.message.startswith("Nothing to send"):
                    return  # you said cancel (or send) in time
                res.intent = "whatsapp_message"
                self.notify(res)

            import threading as _t
            _t.Thread(target=fire, daemon=True).start()
            return Result(ok=True, message=f"{pre}WhatsApp → {label} (+{phone}): “{msg}”\n"
                                           f"Sending in {delay:.0f} s — say 'cancel' to stop (or 'send' now).",
                          data={"speak": f"Sending to {label}: {msg}. Say cancel to stop.",
                                "awaiting_confirmation": True, "auto_send": True})
        where = f"(+{phone})" if phone else "(found by WhatsApp search — check the chat name!)"
        return Result(ok=True, message=f"{pre}WhatsApp → {label} {where}: “{msg}”\nSay 'send' to send it, or 'cancel'.",
                      data={"speak": f"Message to {label}: {msg}. "
                                     + ("Please check it's the right chat. " if by_search else "") + "Should I send it?",
                            "awaiting_confirmation": True, "by_search": by_search})

    # ---- calendar / routines / memory (step 8) ----
    def _do_todays_meetings(self, text: str) -> Result:
        if self.calendar is None:
            return Result(ok=False, message="Calendar isn't set up.")
        return self.calendar.report(text)

    def _do_run_brief(self, text: str) -> Result:
        parts = []
        for name, fn in (("Mail", self._do_summarize_unread_email), ("Calendar", self._do_todays_meetings)):
            r = fn(text if name == "Calendar" else "")
            parts.append((name, r))
        msg = "\n\n".join(f"— {n} —\n{r.message}" for n, r in parts)
        speak = " ".join(r.data.get("speak", "") for _, r in parts if r.data.get("speak"))
        return Result(ok=any(r.ok for _, r in parts), message=msg, data={"speak": speak})

    def _do_morning_brief(self, text: str) -> Result:
        if self.routines is None or self.scheduler is None:
            return Result(ok=False, message="Routines aren't set up.")
        try:
            hour, minute, days = parse_schedule(text)
        except ValueError as e:
            return Result(ok=False, message=f"I couldn't understand the time: {e}")
        name = "morning-brief" if hour < 12 else ("afternoon-brief" if hour < 17 else "evening-brief")
        r = Routine(name, hour, minute, days, brief_command(text))
        exists = name in self.routines.all()

        def create() -> Result:
            self.routines.save(r)
            path = self.scheduler.install(r)
            return Result(ok=True, intent="morning_brief",
                          message=f"Done: '{r.name}' runs {r.when}: {r.command}.\nlaunchd job: {path}",
                          data={"speak": f"Done. I'll brief you {r.when}."})

        self.pending = PendingConfirm(f"{'replace' if exists else 'create'} the routine '{name}' ({r.when})",
                                      create, cancel_message="Okay, no routine created.")
        verb = "Replace your" if exists else "Create a"
        return Result(ok=True, message=f"{verb} routine '{name}' {r.when} that will: {r.command}?\n"
                                       f"Say 'yes' to set it up, or 'cancel'.",
                      data={"speak": f"Should I set up a brief {r.when}?", "awaiting_confirmation": True})

    def _do_remember(self, text: str) -> Result:
        if self.memory is None:
            return Result(ok=False, message="Memory isn't set up.")
        try:
            m = self.memory.remember(text)
        except ValueError as e:
            return Result(ok=False, message=str(e))
        extra = {"contact": " I'll use it when you email them.", "name": " I'll sign your emails with it.",
                 "preference": " I'll follow it when writing emails.", "phone": " I'll use it for WhatsApp.",
                 "alias": " I'll use that name from now on."}.get(m.kind, "")
        return Result(ok=True, message=f"Got it: {m.text}.{extra}", data={"speak": "Got it.", "memory": m.kind})

    def _do_recall(self, text: str) -> Result:
        if self.memory is None:
            return Result(ok=False, message="Memory isn't set up.")
        if re.search(r"\bwhat do you (?:remember|know)\b(?!\s+about\s+\w+\s+\w)", text, re.I) and \
                not re.search(r"'s\b", text):
            items = self.memory.all()[-10:]
            if not items:
                return Result(ok=True, message="I don't remember anything yet.",
                              data={"speak": "I don't remember anything yet."})
            return Result(ok=True, message="I remember:\n" + "\n".join(f"• {m.text}" for m in items),
                          data={"speak": f"I remember {len(items)} things. " + items[-1].text})
        hits = self.memory.search(text)
        if not hits:
            return Result(ok=False, message="I don't remember anything about that.",
                          data={"speak": "I don't remember anything about that."})
        return Result(ok=True, message="\n".join(f"• {m.text}" for m, _ in hits), data={"speak": hits[0][0].text})

    def _do_forget(self, text: str) -> Result:
        if self.memory is None:
            return Result(ok=False, message="Memory isn't set up.")
        m = self.memory.forget(text)
        if m is None:
            return Result(ok=False, message="I couldn't find that in my memory.", data={"speak": "I couldn't find that."})
        return Result(ok=True, message=f"Forgot: {m.text}", data={"speak": "Forgotten."})

    def _do_summarize_unread_email(self, text: str) -> Result:
        if self.inbox is None:
            return Result(ok=False, message="Mail reading isn't set up.")
        return self.inbox.report()

    def _do_help(self, text: str) -> Result:
        lines = [f"- {i.description}" + ("" if i.status == "ready" else f" (coming, step {i.step})") for i in CATALOG]
        return Result(ok=True, message="I can:\n" + "\n".join(lines))

    def _do_calculate(self, text: str) -> Result:
        expr = calc_tool.parse_expression(text)
        value = None
        if expr:
            try:
                value = calc_tool.safe_eval(expr)
            except calc_tool.CalcError:
                value = None
        if value is None and self.llm is not None:
            args = self.llm.structured(
                "Convert the user's request into a Python arithmetic expression. Do NOT compute it. "
                "Use only numbers, + - * / ** % parentheses and sqrt(). Return null if there is no calculation.",
                text, CalculateArgs)
            if args and args.expression:
                expr = args.expression
                try:
                    value = calc_tool.safe_eval(expr)
                except calc_tool.CalcError as e:
                    return Result(ok=False, message=f"Couldn't compute {expr!r}: {e}")
        if value is None:
            return Result(ok=False, message="I couldn't find a calculation in that.")
        out = calc_tool.format_number(value)
        return Result(ok=True, message=f"{expr} = {out}", data={"expression": expr, "value": value, "value_text": out})

    def _do_open_app(self, text: str) -> Result:
        name = app_tool.extract_app_name(text)
        target = self._resolve_app(name) if name else None
        if target is None and self.llm is not None:
            args = self.llm.structured(
                "Extract the name of the app or website the user wants to open. Return null if unclear.",
                text, OpenAppArgs)
            if args and args.app:
                name = args.app
                target = self._resolve_app(name)
        if target is None:
            sug = app_tool.suggestions(name or text, self.apps)
            hint = f" Did you mean: {', '.join(sug)}?" if sug else ""
            return Result(ok=False, message=f"Couldn't find an app called {name or text!r}.{hint}")
        ok, msg = app_tool.open_verified(target, dry_run=self.dry_run)
        if ok and target.kind == "app":
            self.last_app = target.value
        return Result(ok=ok, message=msg, data={"target": target.__dict__})
