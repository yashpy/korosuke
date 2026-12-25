"""Screen context: what email / text is in front of the user right now.

Order: Mail.app selected message -> Outlook selected message -> OCR of the front window (Apple Vision).
Our own terminal/editor windows are skipped so typed commands still see the app behind them.
"""
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from .email import EMAIL_RE, as_quote, run_osascript  # noqa: F401  (as_quote kept for scripts)

SKIP_APPS = {"Terminal", "iTerm2", "Code", "Visual Studio Code", "Cursor", "Claude", "Korosuke", "Python",
             "Window Server", "Dock", "Control Center", "SystemUIServer", "Notification Center"}


@dataclass
class FrontWindow:
    app: str
    title: str
    window_id: int


class EmailOnScreen(BaseModel):
    sender_name: str | None = Field(None, description="Sender's display name; null if not visible")
    sender_address: str | None = Field(None, description="Sender's email address; null if not visible")
    subject: str | None = Field(None, description="Email subject; null if not visible")
    body: str | None = Field(None, description="The email's message text; null if no email is visible")


@dataclass
class ScreenContext:
    app: str
    title: str
    source: str  # "mail" | "outlook" | "ocr" | "none"
    text: str
    email: EmailOnScreen | None = None


def front_window(skip: set[str] = SKIP_APPS) -> FrontWindow | None:
    """Topmost normal window not belonging to a skipped app (front-to-back order from WindowServer)."""
    import Quartz

    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        owner = str(w.get("kCGWindowOwnerName", ""))
        if w.get("kCGWindowLayer", 1) != 0 or owner in skip:
            continue
        b = w.get("kCGWindowBounds", {})
        if b.get("Width", 0) < 200 or b.get("Height", 0) < 150:
            continue
        return FrontWindow(owner, str(w.get("kCGWindowName", "") or ""), int(w["kCGWindowNumber"]))
    return None


def has_screen_permission(request: bool = True) -> bool:
    import Quartz

    if Quartz.CGPreflightScreenCaptureAccess():
        return True
    if request:
        Quartz.CGRequestScreenCaptureAccess()  # shows the macOS prompt once
    return False


def capture(window_id: int, out: Path) -> Path:
    subprocess.run(["screencapture", "-x", "-o", f"-l{window_id}", str(out)], check=True, timeout=15)
    return out


def ocr(image: Path) -> str:
    """Apple Vision text recognition, accurate mode, top-to-bottom order."""
    import Vision
    from Foundation import NSURL

    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(True)
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(image)), None)
    ok, err = handler.performRequests_error_([req], None)
    if not ok:
        raise RuntimeError(f"OCR failed: {err}")
    obs = req.results() or []
    # Vision's y origin is bottom-left: sort by -y then x for reading order
    rows = sorted(obs, key=lambda o: (-round(o.boundingBox().origin.y, 2), o.boundingBox().origin.x))
    return "\n".join(o.topCandidates_(1)[0].string() for o in rows if o.topCandidates_(1))


MAIL_SELECTED = '''tell application "Mail"
  set sel to selection
  if sel is {} then return ""
  set m to item 1 of sel
  return (sender of m) & linefeed & (subject of m) & linefeed & (content of m)
end tell'''

OUTLOOK_SELECTED = '''tell application "Microsoft Outlook"
  set sel to current messages
  if sel is {} then return ""
  set m to item 1 of sel
  set s to sender of m
  return (name of s) & " <" & (address of s) & ">" & linefeed & (subject of m) & linefeed & (plain text content of m)
end tell'''


def parse_native(raw: str) -> EmailOnScreen | None:
    from email.utils import parseaddr

    parts = raw.split("\n", 2)
    if len(parts) < 2 or not raw.strip():
        return None
    name, addr = parseaddr(parts[0])
    return EmailOnScreen(sender_name=name or None, sender_address=addr or None,
                         subject=parts[1] or None, body=(parts[2] if len(parts) > 2 else "")[:4000] or None)


EXTRACT_SYSTEM = (
    "The text below was read from the user's screen with OCR. If an email is open, extract the sender's name, "
    "the sender's address (only if literally visible), the subject and the message text of the email that is open. "
    "Use null for anything not visible. Ignore menus, folder lists and other emails in a list."
)


class ScreenReader:
    def __init__(self, llm=None, runner=run_osascript, window_fn=front_window, capture_fn=capture, ocr_fn=ocr,
                 permission_fn=has_screen_permission):
        self.llm, self.runner = llm, runner
        self.window_fn, self.capture_fn, self.ocr_fn, self.permission_fn = window_fn, capture_fn, ocr_fn, permission_fn

    def read(self, want_email: bool = False) -> ScreenContext:
        w = self.window_fn()
        if w is None:
            return ScreenContext("", "", "none", "")
        if w.app == "Mail":
            ok, raw = self.runner(MAIL_SELECTED)
            if ok and (e := parse_native(raw)):
                return ScreenContext(w.app, w.title, "mail", raw, e)
        if w.app == "Microsoft Outlook":
            ok, raw = self.runner(OUTLOOK_SELECTED)
            if ok and (e := parse_native(raw)):
                return ScreenContext(w.app, w.title, "outlook", raw, e)
        if not self.permission_fn():
            from ..setup_wizard import host_app
            app = host_app()
            raise PermissionError(f"Screen Recording permission is needed: System Settings → Privacy & Security → "
                                  f"Screen Recording → turn ON “{app}”, then quit and reopen {app}.")
        with tempfile.TemporaryDirectory() as d:
            text = self.ocr_fn(self.capture_fn(w.window_id, Path(d) / "w.png"))
        ctx = ScreenContext(w.app, w.title, "ocr", text)
        if want_email and self.llm is not None and text.strip():
            e = self.llm.structured(EXTRACT_SYSTEM, text[:6000], EmailOnScreen)
            if e is not None and e.sender_address and not EMAIL_RE.fullmatch(e.sender_address):
                e.sender_address = None  # model guessed a non-address
            if e is not None and e.sender_address and e.sender_address not in text:
                e.sender_address = None  # never trust an address that isn't literally on screen
            ctx.email = e if e and (e.body or e.subject) else None
        return ctx
