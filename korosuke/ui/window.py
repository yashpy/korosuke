"""Main Korosuke window (opens from the Dock, like a normal app). Pure AppKit, main thread only."""
from collections.abc import Callable

import AppKit
import objc
from Foundation import NSMakeRect, NSObject


class _Target(NSObject):
    """Bridges an AppKit button/field action to a Python callable."""

    def initWithCallback_(self, cb):
        self = objc.super(_Target, self).init()
        if self is None:
            return None
        self.cb = cb
        return self

    def fire_(self, sender):
        self.cb(sender)


def _label(text: str, frame, size: float = 13, bold: bool = False, gray: bool = False, wrap: bool = False):
    f = AppKit.NSTextField.wrappingLabelWithString_(text) if wrap else AppKit.NSTextField.labelWithString_(text)
    f.setFrame_(frame)
    f.setFont_(AppKit.NSFont.boldSystemFontOfSize_(size) if bold else AppKit.NSFont.systemFontOfSize_(size))
    if gray:
        f.setTextColor_(AppKit.NSColor.secondaryLabelColor())
    f.setSelectable_(wrap)
    return f


STATUS_TEXT = {"idle": "🐱  Ready", "listening": "🎙  Listening…", "thinking": "💭  Thinking…",
               "waiting": "❓  Waiting for your answer", "error": "⚠️  Something went wrong"}


class MainWindow:
    W, H = 460, 400

    def __init__(self, hint: str, on_toggle: Callable[[], None], on_command: Callable[[str], None],
                 on_test_mic: Callable[[], None], on_permissions: Callable[[], None],
                 continuous: bool = False, on_pause: Callable[[], None] | None = None):
        self.continuous = continuous
        self._targets = []  # keep ObjC targets alive
        style = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                 | AppKit.NSWindowStyleMaskMiniaturizable)
        self.win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, self.W, self.H), style, AppKit.NSBackingStoreBuffered, False)
        self.win.setTitle_("Korosuke")
        self.win.setReleasedWhenClosed_(False)  # closing just hides; Korosuke keeps running
        self.win.center()
        v = self.win.contentView()
        W = self.W

        self.status = _label(self._status_text("idle"), NSMakeRect(20, 345, W - 40, 32), size=22, bold=True)
        v.addSubview_(self.status)

        self.listen = AppKit.NSButton.alloc().initWithFrame_(NSMakeRect((W - 240) / 2, 285, 240, 48))
        self.listen.setTitle_(self._button_text("idle"))
        self.listen.setBezelStyle_(AppKit.NSBezelStyleRounded)
        self.listen.setFont_(AppKit.NSFont.systemFontOfSize_(17))
        self._bind(self.listen, lambda s: on_toggle())
        v.addSubview_(self.listen)

        self.hint = _label(hint, NSMakeRect(20, 258, W - 40, 20), size=12, gray=True)
        self.hint.setAlignment_(AppKit.NSTextAlignmentCenter)
        v.addSubview_(self.hint)

        v.addSubview_(_label("Heard", NSMakeRect(20, 228, 60, 18), size=12, bold=True))
        self.heard = _label("—", NSMakeRect(80, 228, W - 100, 18), size=12)
        v.addSubview_(self.heard)

        v.addSubview_(_label("Result", NSMakeRect(20, 200, 60, 18), size=12, bold=True))
        self.result = _label("—", NSMakeRect(20, 92, W - 40, 106), size=12, wrap=True)
        v.addSubview_(self.result)

        self.field = AppKit.NSTextField.alloc().initWithFrame_(NSMakeRect(20, 52, W - 110, 28))
        self.field.setPlaceholderString_("…or type a command, e.g. open whatsapp")
        self._bind(self.field, lambda s: self._submit(on_command))  # Enter key
        v.addSubview_(self.field)
        go = AppKit.NSButton.alloc().initWithFrame_(NSMakeRect(W - 84, 50, 64, 32))
        go.setTitle_("Go")
        go.setBezelStyle_(AppKit.NSBezelStyleRounded)
        self._bind(go, lambda s: self._submit(on_command))
        v.addSubview_(go)

        buttons = [("Test microphone", on_test_mic), ("Permissions", on_permissions)]
        if continuous and on_pause:
            buttons.append(("Pause listening", on_pause))
        self.pause_button = None
        for i, (title, cb) in enumerate(buttons):
            b = AppKit.NSButton.alloc().initWithFrame_(NSMakeRect(20 + i * 142, 12, 134, 30))
            if title == "Pause listening":
                self.pause_button = b
            b.setTitle_(title)
            b.setBezelStyle_(AppKit.NSBezelStyleRounded)
            self._bind(b, lambda s, cb=cb: cb())
            v.addSubview_(b)

    def _bind(self, control, cb) -> None:
        t = _Target.alloc().initWithCallback_(cb)
        self._targets.append(t)
        control.setTarget_(t)
        control.setAction_("fire:")

    def _submit(self, on_command) -> None:
        text = str(self.field.stringValue()).strip()
        if text:
            self.field.setStringValue_("")
            on_command(text)

    def show(self) -> None:
        AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        self.win.makeKeyAndOrderFront_(None)

    def _status_text(self, st: str) -> str:
        if self.continuous and st == "idle":
            return "👂  Listening — just talk"
        if self.continuous and st == "listening":
            return "🎙  Go ahead — I'm listening"
        if st == "paused":
            return "⏸  Listening paused"
        return STATUS_TEXT.get(st, STATUS_TEXT["idle"])

    def _button_text(self, st: str) -> str:
        if self.continuous:
            return "🎙  Listening…" if st == "listening" else "👂  Always on — no click needed"
        return "■  Stop listening" if st == "listening" else "▶︎  Start listening"

    def update(self, snap: dict) -> None:
        st = snap.get("status", "idle")
        self.status.setStringValue_(self._status_text(st))
        self.listen.setTitle_(self._button_text(st))
        if self.pause_button is not None:
            self.pause_button.setTitle_("Resume listening" if st == "paused" else "Pause listening")
        self.heard.setStringValue_(snap.get("heard") or "—")
        self.result.setStringValue_((snap.get("result") or "—")[:600])
