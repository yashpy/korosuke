"""Wire settings, cache, embedder, LLM and router together."""
import sys

from .cache import Cache
from .config import Settings
from .embeddings import HashingEmbedder, OllamaEmbedder, ollama_has_model
from .hybrid import HybridIndex
from .intents import index_items
from .llm import OllamaLLM
from .logs import CallLog
from .planner import ActionLog, Agent
from .router import Router
from .tools import apps as app_tool
from .google_auth import GoogleAccounts
from .tools.email import ContactBook, EmailComposer, pick_backend
from .tools.inbox import AppleMailSource, GmailSource, InboxService
from .memory import MemoryStore
from .routines import LaunchdScheduler, RoutineStore
from .tools.calendar import CalendarService, EventKitSource, GoogleCalendarSource
from .tools.dock import dock_apps
from .tools.screen import ScreenReader
from .tools.whatsapp import PhoneBook


def build_router(s: Settings, dry_run: bool | None = None) -> Router:
    cache = Cache(s.home / "cache.sqlite")
    log = CallLog(s.home / "logs" / "calls.jsonl")

    if ollama_has_model(s.ollama_url, s.embed_model):
        embedder = OllamaEmbedder(s.ollama_url, s.embed_model, cache, log)
    else:
        print(f"[warn] Ollama model {s.embed_model!r} not available; using offline hashing embedder "
              f"(weaker paraphrase matching). Run: ollama pull {s.embed_model}", file=sys.stderr)
        embedder = HashingEmbedder()

    llm = OllamaLLM(s.ollama_url, s.llm_model, cache, log, timeout=s.llm_timeout) \
        if ollama_has_model(s.ollama_url, s.llm_model) else None
    if llm is None:
        print(f"[warn] LLM {s.llm_model!r} not available; fallback understanding disabled.", file=sys.stderr)

    index = HybridIndex(index_items(), embedder, semantic_weight=s.semantic_weight)
    dry = s.dry_run if dry_run is None else dry_run
    apps = app_tool.installed_apps()
    for name in dock_apps():
        apps.setdefault(name.lower(), name)
    email = EmailComposer(llm, pick_backend(s.email_app, apps),
                          ContactBook(s.home / "contacts.json", s.use_mac_contacts), s.user_name, dry_run=dry)
    memory = MemoryStore(s.home / "memory.json", s.home / "contacts.json", embedder)
    phonebook = PhoneBook(s.home / "phones.json", s.use_mac_contacts, default_cc=s.default_country_code,
                          aliases=memory.aliases)
    memory.phonebook = phonebook
    email.memory = memory
    sources = gmail_sources(s)
    if s.use_apple_mail and not sources:  # Gmail API not set up: use accounts added to Mail.app instead
        sources = [AppleMailSource()]
    inbox = InboxService(sources, llm, s.unread_per_account,
                         setup_hint="Add your accounts in System Settings → Internet Accounts (or see README → Gmail).")
    router = Router(index, llm, threshold=s.intent_threshold, margin=s.intent_margin, dry_run=dry, apps=apps,
                  email=email, confirm_timeout=s.confirm_timeout, inbox=inbox,
                  screen=ScreenReader(llm), calendar=CalendarService(calendar_sources(s)),
                  routines=RoutineStore(s.home / "routines.json"),
                  scheduler=LaunchdScheduler(log_dir=s.home / "logs"),
                  memory=memory, briefs_dir=s.home / "briefs", whatsapp=phonebook, dock=dock_apps,
                  snippets_dir=s.snippets_dir)
    router.auto_send, router.auto_send_delay = s.whatsapp_auto_send, s.auto_send_delay
    return router


def calendar_sources(s: Settings) -> list:
    out = []
    try:
        out.append(EventKitSource())  # macOS asks for Calendar access on first use
    except Exception as e:
        print(f"[warn] macOS Calendar unavailable: {e}", file=sys.stderr)
    accounts = GoogleAccounts(s.google_dir)
    for label in accounts.labels():
        try:
            out.append(GoogleCalendarSource.from_accounts(accounts, label))
        except Exception as e:
            print(f"[warn] Google Calendar {label!r} unavailable: {e}", file=sys.stderr)
    return out


def gmail_sources(s: Settings) -> list:
    accounts = GoogleAccounts(s.google_dir)
    out = []
    for label in accounts.labels():
        try:
            out.append(GmailSource.from_accounts(accounts, label))
        except Exception as e:  # expired/revoked token: report, keep going
            print(f"[warn] Gmail account {label!r} unavailable: {e}", file=sys.stderr)
    return out


def build_agent(s: Settings, dry_run: bool | None = None) -> Agent:
    return Agent(build_router(s, dry_run), ActionLog(s.home / "logs" / "actions.jsonl"))
