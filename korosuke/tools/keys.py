"""Press keys / paste text by posting events directly (Quartz), instead of `osascript … System Events`.

Posting events needs Accessibility permission for the app Korosuke runs in. If it's missing we show the
macOS prompt ("Korosuke would like to control this computer") and tell the user what to switch on.
"""
import os
import subprocess
import time
from pathlib import Path

RETURN, V, F, A = 36, 9, 3, 0
CMD = 1 << 20  # kCGEventFlagMaskCommand


class NeedsAccessibility(PermissionError):
    pass


def _fifo() -> str | None:
    """Inside Korosuke.app the launcher (which macOS trusts) presses keys for us via this FIFO."""
    p = os.environ.get("KOROSUKE_KEYS_FIFO")
    return p if p and os.path.exists(p) else None


def _send(line: str) -> bool:
    path = _fifo()
    if not path:
        return False
    fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    try:
        os.write(fd, (line + "\n").encode())
    finally:
        os.close(fd)
    return True


def trusted(prompt: bool = False) -> bool:
    if _fifo():
        if prompt:
            _send("prompt")
            time.sleep(0.3)
        status = Path(_fifo()).with_name("ax_status")
        try:
            return status.read_text().strip() == "1"
        except OSError:
            return False
    try:
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
    except ImportError:
        return True
    return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: bool(prompt)}))


def require() -> None:
    if not trusted(prompt=True):
        subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"],
                       check=False)
        raise NeedsAccessibility(
            "macOS needs your OK first: System Settings → Privacy & Security → Accessibility → turn ON “Korosuke”, "
            "then quit and reopen Korosuke and try again.")


def press(keycode: int, flags: int = 0) -> None:
    if _send(f"press {int(keycode)} {int(flags)}"):
        time.sleep(0.06)
        return
    import Quartz

    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(None, keycode, down)
        Quartz.CGEventSetFlags(ev, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.02)


def type_text(text: str) -> None:
    """Paste text via the clipboard (handles any language/emoji), restoring the old clipboard."""
    old = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout
    subprocess.run(["pbcopy"], input=text, text=True)
    press(V, CMD)
    time.sleep(0.3)
    subprocess.run(["pbcopy"], input=old, text=True)


def activate(app: str, wait: float = 0.8) -> None:
    subprocess.run(["open", "-a", app], check=False)
    time.sleep(wait)
