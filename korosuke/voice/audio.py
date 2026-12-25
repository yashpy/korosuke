"""Microphone recorder -> mono float32 at 16 kHz.

start() / stop() are called by the talk key or the menu. Optional silence auto-stop: once you've spoken,
`silence_s` seconds of quiet (or `max_seconds` total) calls `on_auto_stop` so you don't have to tap again.
"""
import threading
import time

import numpy as np

SAMPLE_RATE = 16_000


def pick_input(preference: str = "auto", devices=None, default_name: str = "") -> int | None:
    """Choose a microphone. 'auto' = the Mac's built-in mic if present (Bluetooth earbud mics are weak and
    force headphones into low-quality call mode), else the system default. Any other value = name substring."""
    if devices is None:
        import sounddevice as sd
        devices = sd.query_devices()
    inputs = [(i, str(d["name"])) for i, d in enumerate(devices) if d.get("max_input_channels", 0) > 0]
    pref = (preference or "auto").strip().lower()
    if pref in {"default", "system"}:
        return None
    wanted = ["macbook", "built-in", "internal"] if pref == "auto" else [pref]
    for w in wanted:
        for i, name in inputs:
            if w in name.lower():
                return i
    return None  # fall back to the system default input


class Recorder:
    def __init__(self, sample_rate: int = SAMPLE_RATE, max_seconds: float = 30.0, silence_s: float = 1.5,
                 speech_rms: float = 0.004, on_auto_stop=None, clock=time.monotonic, calib_chunks: int = 4,
                 input_device: str = "auto"):
        self.sample_rate = sample_rate
        self.max_frames = int(max_seconds * sample_rate)
        self.silence_s, self.speech_rms = silence_s, speech_rms
        self.on_auto_stop = on_auto_stop
        self.clock = clock
        self._chunks: list[np.ndarray] = []
        self._frames = 0
        self._lock = threading.Lock()
        self._stream = None
        self._heard = False
        self._last_voice = 0.0
        self._fired = False
        self.calib_chunks = calib_chunks
        self.input_pref = input_device
        self._noise: list[float] = []
        self.threshold = speech_rms

    def _reset(self) -> None:
        self._chunks, self._frames = [], 0
        self._heard, self._last_voice, self._fired = False, self.clock(), False
        self._noise, self.threshold = [], self.speech_rms

    def _callback(self, indata, frames, time_info, status):  # sounddevice thread
        chunk = indata[:, 0].copy()
        fire = False
        with self._lock:
            if self._frames < self.max_frames:
                self._chunks.append(chunk)
                self._frames += frames
            now = self.clock()
            rms = float(np.sqrt(np.mean(chunk ** 2)))
            if len(self._noise) < self.calib_chunks:  # first ~0.1-0.4 s: learn the room's background level
                self._noise.append(rms)
                self.threshold = max(self.speech_rms, 2.5 * float(np.median(self._noise)))
            if rms >= self.threshold:
                self._heard, self._last_voice = True, now
            quiet = self._heard and self.silence_s > 0 and now - self._last_voice >= self.silence_s
            if (quiet or self._frames >= self.max_frames) and not self._fired and self.on_auto_stop:
                self._fired = fire = True
        if fire:  # never call back into the session from the audio thread
            threading.Thread(target=self.on_auto_stop, daemon=True).start()

    def device_name(self) -> str:
        try:
            import sounddevice as sd
            idx = pick_input(self.input_pref)
            return str(sd.query_devices(idx)["name"] if idx is not None else sd.query_devices(kind="input")["name"])
        except Exception:
            return "unknown"

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        import sounddevice as sd  # imported lazily: needs PortAudio + mic permission

        if self._stream is not None:
            return
        with self._lock:
            self._reset()
        self._stream = sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32",
                                      callback=self._callback, device=pick_input(self.input_pref))
        self._stream.start()

    def stop(self) -> np.ndarray:
        if self._stream is None:
            return np.zeros(0, dtype=np.float32)
        self._stream.stop()
        self._stream.close()
        self._stream = None
        with self._lock:
            return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)


def mic_test(seconds: float = 4.0, sample_rate: int = SAMPLE_RATE, input_device: str = "auto") -> tuple[str, np.ndarray]:
    """Record a few seconds from the chosen input. -> (device name, audio)."""
    import sounddevice as sd

    idx = pick_input(input_device)
    name = str(sd.query_devices(idx)["name"] if idx is not None else sd.query_devices(kind="input")["name"])
    a = sd.rec(int(seconds * sample_rate), samplerate=sample_rate, channels=1, dtype="float32", device=idx)
    sd.wait()
    return name, a[:, 0].copy()


def level_bar(rms: float) -> str:
    """0..10 bar for speech loudness (rms 0.0 .. ~0.1)."""
    n = 0 if rms <= 0 else min(10, max(1, int(round((np.log10(rms) + 4) / 3 * 10))))
    return "▮" * n + "▯" * (10 - n)
