"""Always-on listening: the mic stays open, speech is cut into utterances, and only utterances that start
with the wake word ("Korosuke …") become commands.

- "Korosuke, open notes"          -> runs "open notes"
- "open notes" / "send message to baba saying hi" -> also runs: clear commands don't need the name
  (set KOROSUKE_REQUIRE_WAKE_WORD=true to always require it)
- "Korosuke" … (pause) "open notes" -> follow-up window: the next utterance is the command
- If Korosuke asked you something ("Should I send it?"), answer without the name ("send", "cancel", …)
- While Korosuke itself is talking, the mic input is ignored (it must not hear itself)
Everything is transcribed locally; nothing is stored except the last utterance (~/.korosuke/last_recording.wav).
"""
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable

import numpy as np

from ..wake import detect_wake
from .tts import speech_text

SAMPLE_RATE = 16_000
BLOCK = 1600  # 0.1 s


class Segmenter:
    """Energy-based utterance detector with an adaptive noise floor. Pure logic: feed 0.1 s blocks."""

    def __init__(self, silence_s: float = 0.8, min_speech_s: float = 0.35, max_s: float = 15.0,
                 preroll_s: float = 0.3, floor_rms: float = 0.004, ratio: float = 3.0):
        self.silence_blocks = max(1, int(silence_s * 10))
        self.min_blocks = max(1, int(min_speech_s * 10))
        self.max_blocks = int(max_s * 10)
        self.floor_rms, self.ratio = floor_rms, ratio
        self.noise = floor_rms
        self.pre: deque = deque(maxlen=max(1, int(preroll_s * 10)))
        self.cur: list[np.ndarray] = []
        self.voiced = 0
        self.quiet = 0

    @property
    def threshold(self) -> float:
        return max(self.floor_rms, self.noise * self.ratio)

    def feed(self, block: np.ndarray) -> np.ndarray | None:
        """Returns a finished utterance (float32 array) or None."""
        rms = float(np.sqrt(np.mean(block ** 2))) if block.size else 0.0
        speaking = rms >= self.threshold
        if not self.cur:
            if speaking:
                self.cur = list(self.pre) + [block]
                self.voiced, self.quiet = 1, 0
            else:
                self.noise = 0.95 * self.noise + 0.05 * rms  # learn the room while nobody talks
                self.pre.append(block)
            return None
        self.cur.append(block)
        if speaking:
            self.voiced += 1
            self.quiet = 0
        else:
            self.quiet += 1
        if self.quiet >= self.silence_blocks or len(self.cur) >= self.max_blocks:
            out, voiced = np.concatenate(self.cur), self.voiced
            self.cur, self.voiced, self.quiet = [], 0, 0
            self.pre.clear()
            return out if voiced >= self.min_blocks else None
        return None

    def reset(self) -> None:
        self.cur, self.voiced, self.quiet = [], 0, 0
        self.pre.clear()


_COMMAND_START = re.compile(
    r"^(?:(?:please|can you|could you|hey|ok|okay)[\s,]+)*"
    r"(?:open|launch|start|close|quit|switch to|go to|send|message|text|whats\s?app|tell|ask|e-?mail|mail|write|"
    r"reply|respond|search|google|look up|find|locate|calculate|compute|summari[sz]e|read (?:my|me|this|out)|"
    r"check my|show me|remember|forget|brief me|set up|schedule|paste|put|type|give me|what(?:'s| is) on my|"
    r"what meetings|any unread)\b", re.IGNORECASE)


def looks_like_command(text: str) -> bool:
    """A sentence that clearly starts like an instruction (used when the wake word is optional)."""
    t = text.strip(" .!?,").lower()
    words = re.findall(r"[\w']+", t)
    if not (2 <= len(words) <= 30) or len(set(words)) <= len(words) / 2:  # "Go! Go! Go! Go!" chants
        return False
    return bool(_COMMAND_START.match(t))


class ContinuousListener:
    def __init__(self, agent, transcriber, speaker, agent_name: str = "Korosuke", aliases: list[str] | None = None,
                 on_state: Callable[[str, str], None] | None = None, on_event: Callable[[str], None] = print,
                 follow_up_s: float = 8.0, segmenter: Segmenter | None = None, sound: Callable[[str], None] | None = None,
                 clock=time.monotonic, input_device: str = "auto", require_wake_word: bool = False):
        self.agent, self.transcriber, self.speaker = agent, transcriber, speaker
        self.name, self.aliases = agent_name, aliases or []
        self.on_state = on_state or (lambda s, d: None)
        self.on_event = on_event
        self.follow_up_s, self.clock = follow_up_s, clock
        self.seg = segmenter or Segmenter()
        self.sound = sound or (lambda n: None)
        self.input_device = input_device
        self.require_wake_word = require_wake_word
        self.armed_until = 0.0
        self.paused = False
        self._mute_until = 0.0
        self._q: queue.Queue = queue.Queue(maxsize=600)
        self._stream = None
        self._stop = threading.Event()
        self._busy = threading.Lock()

    # ---------------------------------------------------------------- control
    def arm(self) -> None:
        """Same as saying the wake word: the next thing you say is a command (button / talk key)."""
        self.armed_until = self.clock() + self.follow_up_s
        self.sound("Tink")
        self.on_state("listening", "")

    def pause(self) -> None:
        """Really release the microphone (macOS's orange mic dot goes away), not just ignore it."""
        self.paused = True
        self._close_stream()
        self.seg.reset()
        self.on_state("paused", "")

    def resume(self) -> None:
        self.paused = False
        self._open_stream()
        self.on_state("idle", "")

    def _open_stream(self) -> None:
        if self._stream is not None:
            return
        import sounddevice as sd

        from .audio import pick_input

        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                      device=pick_input(self.input_device), callback=self._callback)
        self._stream.start()

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None
        while not self._q.empty():  # drop audio captured before the pause
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    @property
    def mic_open(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        self._stop.clear()
        self._open_stream()
        threading.Thread(target=self._loop, daemon=True, name="korosuke-listen").start()

    def stop(self) -> None:
        self._stop.set()
        self._close_stream()

    # ---------------------------------------------------------------- audio
    def _callback(self, indata, frames, time_info, status):
        try:
            self._q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def _speaking(self) -> bool:
        proc = getattr(self.speaker, "_proc", None)
        talking = proc is not None and proc.poll() is None
        if talking:
            self._mute_until = self.clock() + 0.6  # tail of Korosuke's own voice
        return talking or self.clock() < self._mute_until

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                block = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            self.feed(block)

    def feed(self, block: np.ndarray) -> None:
        """One 0.1 s block from the mic (also used directly by tests)."""
        if self.paused or self._speaking() or self._busy.locked():
            self.seg.reset()
            return
        utt = self.seg.feed(block)
        if utt is not None:
            self.handle_utterance(utt)

    # ---------------------------------------------------------------- understanding
    def handle_utterance(self, audio: np.ndarray) -> None:
        with self._busy:
            text = self.transcriber.transcribe(audio)
            if not text:
                return
            now = self.clock()
            w = detect_wake(text, self.name, self.aliases)
            expects = getattr(self.agent, "expects", None)
            if w.woke and not w.command.strip(" .,!?"):
                self.on_event(f'👂 "{text}" → yes?')
                self.arm()
                self.speaker.say("Yes?")
                return
            from ..confirm import classify_reply

            if re.match(r"^\W*(?:korosuke\W+)?(?:pause|stop) listening\b|^\W*(?:korosuke\W+)?(?:go to sleep|mute yourself)\b",
                        text, re.IGNORECASE):
                self.on_event(f'🗣  "{text}" → pausing')
                self.pause()
                self.speaker.say("Paused. The microphone is off. Tap right Option or click Resume to wake me.")
                return

            if w.woke:
                command = w.command
            elif expects == "confirm" and classify_reply(text) is not None:
                command = text  # "send" / "cancel" — only clear yes/no words, so TV audio can't answer for you
            elif expects == "text" and now < self.armed_until:
                command = text  # answer to "What should I tell Baba?"
            elif now < self.armed_until and expects is None:
                command = text  # right after "Korosuke" / Talk now
            elif not self.require_wake_word and expects is None and looks_like_command(text):
                command = text  # "open WhatsApp", "send message to baba saying …" — no name needed
            else:
                self.on_event(f'(ignored, no wake word: "{text}")')
                return
            self._run(command.strip())

    def _run(self, command: str) -> None:
        self.sound("Pop")
        self.on_event(f'🗣  "{command}"')
        self.on_state("heard", command)
        res = self.agent.handle(command)
        self.on_event(("✓ " if res.ok else "· ") + res.message)
        self.on_state("result", ("✓ " if res.ok else "· ") + res.message)
        self.speaker.say(speech_text(res))
        # Only keep listening without the name if Korosuke asked something ("Should I send it?");
        # otherwise nearby conversation would trigger commands.
        self.armed_until = (self.clock() + self.follow_up_s) if getattr(self.agent, "expects", None) else 0.0
