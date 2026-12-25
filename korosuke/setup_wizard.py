"""One-time macOS permission setup. `python -m korosuke --setup` walks through every permission,
triggers each macOS prompt in order, and opens the right Settings page when a switch must be flipped.
`python -m korosuke --permissions` only reports status (never prompts).

Permissions belong to the app Korosuke runs inside (Terminal, iTerm, VS Code…), not to Korosuke itself.
"""
import os
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass

PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_"


@dataclass
class Perm:
    key: str
    name: str
    why: str
    status: Callable[[], str]           # "granted" | "denied" | "not asked" | "unknown"
    request: Callable[[], None] | None  # shows the macOS prompt (None = must toggle in Settings)
    pane: str
    needs_restart: bool = False         # macOS only applies it after the host app restarts


def _wait(fn) -> None:
    done = threading.Event()
    fn(lambda *a: done.set())
    done.wait(120)


# ---------------------------------------------------------------- status checks (never prompt)
def _av_status() -> str:
    import AVFoundation as AV

    s = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
    return {0: "not asked", 1: "denied", 2: "denied", 3: "granted"}.get(s, "unknown")


def _ax_status() -> str:
    from ApplicationServices import AXIsProcessTrusted

    return "granted" if AXIsProcessTrusted() else "not asked"


def _listen_status() -> str:
    import Quartz

    return "granted" if Quartz.CGPreflightListenEventAccess() else "not asked"


def _screen_status() -> str:
    import Quartz

    return "granted" if Quartz.CGPreflightScreenCaptureAccess() else "not asked"


def _contacts_status() -> str:
    import Contacts as C

    s = C.CNContactStore.authorizationStatusForEntityType_(C.CNEntityTypeContacts)
    return {0: "not asked", 1: "denied", 2: "denied", 3: "granted", 4: "granted"}.get(s, "unknown")


def _calendar_status() -> str:
    import EventKit as EK

    s = EK.EKEventStore.authorizationStatusForEntityType_(EK.EKEntityTypeEvent)
    return {0: "not asked", 1: "denied", 2: "denied", 3: "granted", 4: "denied"}.get(s, "unknown")


# ---------------------------------------------------------------- requests (show the prompt)
def _av_request() -> None:
    import AVFoundation as AV

    _wait(lambda cb: AV.AVCaptureDevice.requestAccessForMediaType_completionHandler_(AV.AVMediaTypeAudio, cb))


def _ax_request() -> None:
    from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

    AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})


def _listen_request() -> None:
    import Quartz

    Quartz.CGRequestListenEventAccess()


def _screen_request() -> None:
    import Quartz

    Quartz.CGRequestScreenCaptureAccess()


def _contacts_request() -> None:
    import Contacts as C

    store = C.CNContactStore.alloc().init()
    _wait(lambda cb: store.requestAccessForEntityType_completionHandler_(C.CNEntityTypeContacts, cb))


def _calendar_request() -> None:
    import EventKit as EK

    store = EK.EKEventStore.alloc().init()
    if hasattr(store, "requestFullAccessToEventsWithCompletion_"):
        _wait(store.requestFullAccessToEventsWithCompletion_)
    else:
        _wait(lambda cb: store.requestAccessToEntityType_completion_(EK.EKEntityTypeEvent, cb))


PERMS = [
    Perm("mic", "Microphone", "hear you when you hold the talk key", _av_status, _av_request, PANE + "Microphone"),
    Perm("ax", "Accessibility", "see the talk key from any app, paste (⌘V), press Send in WhatsApp",
         _ax_status, _ax_request, PANE + "Accessibility", needs_restart=True),
    Perm("listen", "Input Monitoring", "hear the push-to-talk key while other apps are in front",
         _listen_status, _listen_request, PANE + "ListenEvent", needs_restart=True),
    Perm("screen", "Screen Recording", "read the email or page on your screen (\"reply to this\")",
         _screen_status, _screen_request, PANE + "ScreenCapture", needs_restart=True),
    Perm("contacts", "Contacts", "find mom/dad/professor's number or email", _contacts_status, _contacts_request,
         PANE + "Contacts"),
    Perm("calendar", "Calendars", "tell you today's and tomorrow's meetings", _calendar_status, _calendar_request,
         PANE + "Calendars"),
]

# Automation prompts ("Terminal wants to control X") have no status API; trigger them with harmless scripts.
AUTOMATION = [
    ("System Events", 'tell application "System Events" to get name of first process', "paste and press keys"),
    ("Contacts", 'tell application "Contacts" to count people', "look up people by name"),
    ("Mail", 'tell application "Mail" to count accounts', "read unread mail, draft emails"),
]


def host_app() -> str:
    if os.environ.get("KOROSUKE_APP") == "1":
        return "Korosuke"
    tp = os.environ.get("TERM_PROGRAM", "")
    bundle = os.environ.get("__CFBundleIdentifier", "")
    if "claude" in bundle.lower():
        return "Claude"
    return {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "vscode": "Visual Studio Code"}.get(tp, tp or "your terminal app")


def report() -> list[tuple[Perm, str]]:
    out = []
    for p in PERMS:
        try:
            out.append((p, p.status()))
        except Exception:
            out.append((p, "unknown"))
    return out


def print_report(rows=None) -> None:
    rows = rows if rows is not None else report()
    icon = {"granted": "✅", "denied": "❌", "not asked": "⬜", "unknown": "❔"}
    print(f"Permissions for: {host_app()}\n")
    for p, s in rows:
        print(f"  {icon.get(s, '❔')} {p.name:<17} {s:<10} — {p.why}")
    print("\n  Automation (asked on first use): " + ", ".join(a for a, _, _ in AUTOMATION))


def run_setup(input_fn=input, open_fn=lambda url: subprocess.run(["open", url], check=False),
              osascript=lambda src: subprocess.run(["osascript", "-e", src], capture_output=True, text=True)) -> None:
    host = host_app()
    print(f"\n=== Korosuke setup ===\nmacOS gives these permissions to **{host}** (the app running Korosuke).")
    if host == "Claude":
        print("⚠️  You're inside the Claude app's terminal. Permissions would go to Claude.\n"
              "    Better: quit this, open the macOS Terminal app, and run `python -m korosuke --setup` there.")
        if input_fn("    Continue anyway? [y/N] ").strip().lower() != "y":
            return
    restart = False
    for i, p in enumerate(PERMS, 1):
        s = p.status()
        print(f"\n[{i}/{len(PERMS)}] {p.name} — to {p.why}.")
        if s == "granted":
            print("    ✅ already allowed")
            continue
        if s == "denied":
            print(f"    ❌ previously denied. Opening Settings: turn ON {host} under {p.name}.")
            open_fn(p.pane)
        else:
            print("    A macOS prompt will appear → click **Allow** / **OK**"
                  + (f" → in Settings, turn ON {host}." if p.needs_restart else "."))
            input_fn("    Press Enter to show it… ")
            if p.request:
                p.request()
            if p.needs_restart:
                open_fn(p.pane)
        input_fn("    Press Enter when done… ")
        restart |= p.needs_restart
        print("    " + ("✅ allowed" if p.status() == "granted" else
                        "⏳ will apply after restarting " + host if p.needs_restart else "⚠️ still not allowed"))

    print("\n[Automation] macOS will ask “" + host + " wants to control …” — click **OK** each time.")
    for app, script, why in AUTOMATION:
        input_fn(f"    Press Enter to trigger {app} ({why})… ")
        r = osascript(script)
        ok = getattr(r, "returncode", 1) == 0
        print("    ✅ allowed" if ok else f"    ⚠️ {app}: {(getattr(r, 'stderr', '') or '').strip()[:120]}")

    print("\n=== Done ===")
    if restart:
        print(f"Quit {host} completely (⌘Q) and reopen it so Accessibility / Input Monitoring / Screen Recording apply.")
    print("Check anytime: python -m korosuke --permissions")


def missing() -> list[Perm]:
    return [p for p, st in report() if st != "granted"]


def run_setup_gui(alert, open_fn=lambda url: subprocess.run(["open", url], check=False),
                  osascript=lambda src: subprocess.run(["osascript", "-e", src], capture_output=True, text=True)) -> bool:
    """Menu-bar version: one alert per step instead of terminal prompts. Returns True if a restart is needed."""
    restart = False
    for p in missing():
        st = p.status()
        if st == "denied":
            alert(f"{p.name} is turned off", f"Settings will open. Turn ON “Korosuke” under {p.name} so I can {p.why}.")
            open_fn(p.pane)
            restart |= p.needs_restart
            continue
        msg = (f"So I can {p.why}.\n\nClick Allow on the next prompt"
               + (", then turn ON “Korosuke” in the Settings window that opens." if p.needs_restart else "."))
        alert(f"Next: {p.name}", msg)
        if p.request:
            p.request()
        if p.needs_restart and p.status() != "granted":
            open_fn(p.pane)
            restart = True
    alert("Next: app control", "macOS will ask “Korosuke wants to control …” a few times. Click OK each time.")
    for _app, script, _why in AUTOMATION:
        osascript(script)
    return restart
