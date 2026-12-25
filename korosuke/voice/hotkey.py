"""Talk key via macOS's own event monitors (NSEvent), on the main thread.

Replaces pynput: on current macOS, pynput's listener thread calls a keyboard-layout API (TSM) off the
main queue and the OS kills the process (EXC_BREAKPOINT in dispatch_assert_queue).
"""
from collections.abc import Callable

# virtual key codes (kVK_*)
KEYCODES = {"alt_r": 61, "alt_l": 58, "alt": 58, "cmd_r": 54, "cmd_l": 55, "cmd": 55, "ctrl_r": 62, "ctrl_l": 59,
            "ctrl": 59, "shift_r": 60, "shift_l": 56, "shift": 56, "fn": 63, "f1": 122, "f2": 120, "f3": 99,
            "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111}
# modifier flag for each modifier key code (NSEventModifierFlag*)
MOD_FLAGS = {61: 1 << 19, 58: 1 << 19, 54: 1 << 20, 55: 1 << 20, 62: 1 << 18, 59: 1 << 18, 60: 1 << 17,
             56: 1 << 17, 63: 1 << 23}


def keycode(name: str) -> int:
    n = name.lower().strip()
    if n not in KEYCODES:
        raise ValueError(f"Unknown talk key {name!r}. Use one of: {', '.join(sorted(KEYCODES))}")
    return KEYCODES[n]


class KeyRouter:
    """Turns raw NSEvent data into press/release calls for one key. Pure logic (unit-testable)."""

    def __init__(self, code: int, on_press: Callable[[object], None], on_release: Callable[[object], None],
                 token: object = "KEY"):
        self.code, self.on_press, self.on_release, self.token = code, on_press, on_release, token
        self.flag = MOD_FLAGS.get(code)
        self.down = False

    def flags_changed(self, code: int, flags: int) -> None:
        if self.flag is None or code != self.code:
            return
        pressed = bool(flags & self.flag)
        if pressed and not self.down:
            self.down = True
            self.on_press(self.token)
        elif not pressed and self.down:
            self.down = False
            self.on_release(self.token)

    def key_down(self, code: int, is_repeat: bool) -> None:
        if self.flag is None and code == self.code and not is_repeat:
            self.on_press(self.token)

    def key_up(self, code: int) -> None:
        if self.flag is None and code == self.code:
            self.on_release(self.token)


_MONITORS: list = []  # keep references alive


def install(router: KeyRouter) -> None:
    """Register global + local monitors. Must be called on the main thread of a running NSApplication."""
    import AppKit

    mask = AppKit.NSEventMaskFlagsChanged | AppKit.NSEventMaskKeyDown | AppKit.NSEventMaskKeyUp

    def handle(ev):
        t = ev.type()
        if t == AppKit.NSEventTypeFlagsChanged:
            router.flags_changed(ev.keyCode(), int(ev.modifierFlags()))
        elif t == AppKit.NSEventTypeKeyDown:
            router.key_down(ev.keyCode(), bool(ev.isARepeat()))
        elif t == AppKit.NSEventTypeKeyUp:
            router.key_up(ev.keyCode())

    def local(ev):
        handle(ev)
        return ev

    _MONITORS.append(AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, handle))
    _MONITORS.append(AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, local))


def run_loop(router: KeyRouter) -> None:
    """For the terminal --voice mode: a menu-less app run loop so monitors work. Ctrl-C quits."""
    import signal

    import AppKit
    from PyObjCTools import AppHelper

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    install(router)
    signal.signal(signal.SIGINT, lambda *a: AppHelper.stopEventLoop())
    AppHelper.runConsoleEventLoop(installInterrupt=True)
