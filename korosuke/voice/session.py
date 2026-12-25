"""Push-to-talk session: key down -> record, key up -> transcribe -> understand -> act -> speak.

The core (VoiceSession) has no keyboard/mic dependency so it is unit-testable.
"""
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..planner import Agent  # noqa: F401
from ..router import Router
from ..schemas import Result
from ..wake import detect_wake
from .tts import Speaker, chime, speech_text


class VoiceSession:
    def __init__(self, router: "Router | Agent", recorder, transcriber, speaker: Speaker, agent_name: str = "Korosuke",
                 aliases: list[str] | None = None, min_seconds: float = 0.4, sample_rate: int = 16_000,
                 on_event: Callable[[str], None] = print, sound: Callable[[str], None] = chime,
                 on_state: Callable[[str, str], None] | None = None):
        self.router, self.recorder, self.transcriber, self.speaker = router, recorder, transcriber, speaker
        self.agent_name, self.aliases = agent_name, aliases or []
        self.min_samples = int(min_seconds * sample_rate)
        self.on_event, self.sound = on_event, sound
        self.on_state = on_state or (lambda state, detail: None)
        self._busy = threading.Lock()
        self._state = threading.Lock()  # guards start/stop: a tap and a silence auto-stop can race
        self._recording = False

    def press(self) -> bool:
        """Start recording. Ignored while a previous command is still being processed."""
        if self._recording or self._busy.locked():
            return False
        self.speaker.stop()  # talking over Korosuke interrupts it
        self.sound("Tink")
        self.recorder.start()
        self._recording = True
        self.on_state("listening", "")
        self.on_event("🎙  listening… (tap again or just stop talking)")
        return True

    @property
    def recording(self) -> bool:
        return self._recording

    def toggle(self) -> None:
        """Start/stop mode: first tap starts listening, second tap stops and runs the command."""
        if self._recording:
            threading.Thread(target=self.release, daemon=True).start()
        else:
            self.press()

    def release(self) -> Result | None:
        with self._state:
            if not self._recording:
                return None
            self._recording = False
            audio = self.recorder.stop()
        self.sound("Pop")
        if audio.size < self.min_samples:
            self.on_state("idle", "")
            self.on_event("(too short — hold the key while you speak)")
            return None
        return self.process(audio)

    def process(self, audio: np.ndarray | Path) -> Result | None:
        with self._busy:
            self.on_state("thinking", "")
            text = self.transcriber.transcribe(audio)
            if not text:
                self.on_state("idle", "")
                stats = getattr(self.transcriber, "last_stats", {}) or {}
                if stats and stats.get("peak", 1.0) < 1e-4:
                    msg = ("Your microphone is sending silence. Check System Settings → Privacy & Security → "
                           "Microphone (turn on Korosuke) and Sound → Input (pick the right mic).")
                    self.on_event("🔇 " + msg)
                    self.on_state("result", "· " + msg)
                    self.speaker.say("I can't hear anything from your microphone. Please check the microphone settings.")
                else:
                    self.on_event("(heard nothing)")
                    self.on_state("result", "· Didn't catch that — try again a bit closer to the mic.")
                    self.speaker.say("Sorry, I didn't catch that.")
                return None
            # Holding the key already means "I'm talking to you", so the wake word is optional here.
            w = detect_wake(text, self.agent_name, self.aliases)
            command = w.command if w.woke and w.command else text
            self.on_event(f'🗣  "{text}"')
            self.on_state("heard", text)
            res = self.router.handle(command)
            self.on_event(("✓ " if res.ok else "· ") + res.message)
            self.on_state("result", ("✓ " if res.ok else "· ") + res.message)
            self.speaker.say(speech_text(res))
            return res


def hotkey_allowed() -> bool:
    """Global key listening needs Accessibility/Input Monitoring for the app running Korosuke."""
    try:
        from ApplicationServices import AXIsProcessTrusted
    except ImportError:
        return True
    return bool(AXIsProcessTrusted())


HOTKEY_HELP = ("Push-to-talk can't see key presses yet. System Settings → Privacy & Security → Accessibility "
               "(and Input Monitoring): turn on the app you run Korosuke from, then restart it.")


def key_handlers(session: VoiceSession, target, mode: str = "toggle"):
    """mode 'toggle': tap = start, tap again = stop. mode 'hold': hold to talk, release to send."""
    down = {"v": False}

    def on_press(key):
        if key != target:
            return
        if mode == "hold":
            session.press()  # auto-repeat ignored by the _recording guard
        elif not down["v"]:  # one toggle per physical tap, not per auto-repeat
            session.toggle()
        down["v"] = True

    def on_release(key):
        if key != target:
            return
        down["v"] = False
        if mode == "hold":
            threading.Thread(target=session.release, daemon=True).start()

    return on_press, on_release


def run_push_to_talk(session: VoiceSession, key_name: str, mode: str = "toggle") -> None:
    """Terminal voice mode: block on a native event loop watching the talk key. Ctrl-C to quit."""
    from .hotkey import KeyRouter, keycode, run_loop

    on_press, on_release = key_handlers(session, "KEY", mode)
    run_loop(KeyRouter(keycode(key_name), on_press, on_release))
