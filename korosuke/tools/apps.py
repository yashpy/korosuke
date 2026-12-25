"""Open Mac apps or websites. App names resolved deterministically against installed .app bundles."""
import difflib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

APP_DIRS = [
    Path("/Applications"), Path("/Applications/Utilities"),
    Path("/System/Applications"), Path("/System/Applications/Utilities"),
    Path.home() / "Applications",
]

ALIASES = {
    "calc": "Calculator", "calculator": "Calculator",
    "outlook": "Microsoft Outlook", "word": "Microsoft Word", "excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint", "teams": "Microsoft Teams",
    "chrome": "Google Chrome", "browser": "Safari", "my browser": "Safari",
    "vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "code": "Visual Studio Code",
    "settings": "System Settings", "system preferences": "System Settings",
    "mail": "Mail", "apple mail": "Mail", "files": "Finder", "finder": "Finder",
}

WEBSITES = {
    "gmail": "https://mail.google.com",
    "google mail": "https://mail.google.com",
    "google calendar": "https://calendar.google.com",
    "calendar web": "https://calendar.google.com",
    "youtube": "https://www.youtube.com",
    "google drive": "https://drive.google.com",
    "outlook web": "https://outlook.office.com/mail/",
    "linkedin": "https://www.linkedin.com",
    "chatgpt": "https://chatgpt.com",
}

# Used when an aliased desktop app is not installed.
WEB_FALLBACK = {"Microsoft Outlook": "https://outlook.office.com/mail/", "Microsoft Teams": "https://teams.microsoft.com"}

_TRIGGER = re.compile(
    r"^(?:(?:please|can you|could you|would you|will you|i want to|i wanna|i need to|let's|lets)\s+)*"
    r"(?:open|launch|start|run|fire up|bring up|pull up|go to|switch to|show|load|get me|take me to)\s+"
    r"(?:up\s+)?(?:the\s+|my\s+)?",
)


@dataclass
class Target:
    kind: Literal["app", "url"]
    value: str  # app name or URL


def installed_apps(dirs: list[Path] = APP_DIRS) -> dict[str, str]:
    apps: dict[str, str] = {}
    for d in dirs:
        if d.is_dir():
            for p in d.glob("*.app"):
                apps[p.stem.lower()] = p.stem
    return apps


def extract_app_name(text: str) -> str | None:
    s = re.sub(r"[^\w\s.'-]", " ", text.lower()).strip()
    m = _TRIGGER.match(s)
    if not m:
        return None
    rest = s[m.end():]
    rest = re.sub(r"\b(app|application|for me|please|now|real quick)\b", " ", rest)
    rest = re.sub(r"\s+", " ", rest).strip(" .")
    return rest or None


def resolve(name: str, apps: dict[str, str]) -> Target | None:
    n = name.lower().strip()
    if n in WEBSITES:
        return Target("url", WEBSITES[n])
    if n in ALIASES:
        app = ALIASES[n]
        if app.lower() in apps:
            return Target("app", apps[app.lower()])
        if app in WEB_FALLBACK:
            return Target("url", WEB_FALLBACK[app])
    if n in apps:
        return Target("app", apps[n])
    close = difflib.get_close_matches(n, list(apps), n=1, cutoff=0.75)
    if close:
        return Target("app", apps[close[0]])
    contains = [k for k in apps if n in k.split() or (len(n) >= 4 and n in k)]
    if len(contains) == 1:
        return Target("app", apps[contains[0]])
    if re.fullmatch(r"[\w-]+\.(com|org|net|io|edu|ai|dev)(/\S*)?", n):
        return Target("url", "https://" + n)
    return None


def suggestions(name: str, apps: dict[str, str], n: int = 3) -> list[str]:
    return [apps[k] for k in difflib.get_close_matches(name.lower(), list(apps), n=n, cutoff=0.4)]


_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def _norm(name: str) -> str:
    return _INVISIBLE.sub("", name).strip().casefold()


def is_running(app_name: str, apps=None) -> bool:
    """True if the app is running. Matches the visible name or the .app file name, ignoring invisible characters
    (WhatsApp reports its name as '\u200eWhatsApp')."""
    if apps is None:
        try:
            from AppKit import NSWorkspace
        except ImportError:
            return True  # can't check: assume fine
        apps = [(str(a.localizedName() or ""), str(a.bundleURL().path() if a.bundleURL() else ""))
                for a in NSWorkspace.sharedWorkspace().runningApplications()]
    want = _norm(app_name)
    for name, path in apps:
        if _norm(name) == want or (path and _norm(Path(path).stem) == want):
            return True
    return False


def open_verified(t: Target, dry_run: bool = False, check=is_running, wait_s: float = 4.0,
                  opener=None) -> tuple[bool, str]:
    """Open, then confirm the app is actually running; retry once. URLs can't be verified."""
    import time as _t

    opener = opener or open_target
    ok, msg = opener(t, dry_run)
    if dry_run or not ok or t.kind != "app":
        return ok, msg
    for attempt in (1, 2):
        deadline = _t.time() + wait_s
        while _t.time() < deadline:
            if check(t.value):
                return True, msg + (" (verified)" if attempt == 1 else " (verified after retry)")
            _t.sleep(0.25)
        if attempt == 1:
            opener(t, dry_run)
    return False, f"Tried to open {t.value} twice but it isn't running."


def open_target(t: Target, dry_run: bool = False) -> tuple[bool, str]:
    cmd = ["open", "-a", t.value] if t.kind == "app" else ["open", t.value]
    if dry_run:
        return True, "[dry-run] " + " ".join(cmd)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        return False, proc.stderr.strip() or f"open failed ({proc.returncode})"
    return True, f"Opened {t.value}"
