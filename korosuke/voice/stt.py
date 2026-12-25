"""Local speech-to-text with faster-whisper. Model downloads once on first use (~150 MB for base.en)."""
import subprocess
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

from ..logs import CallLog


def load_audio_file(path: str | Path, sample_rate: int = 16_000) -> np.ndarray:
    """Decode any macOS-readable audio file to mono float32 via `afconvert` (avoids PyAV version issues)."""
    with tempfile.TemporaryDirectory() as d:
        wav = Path(d) / "a.wav"
        subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{sample_rate}", "-c", "1", str(path), str(wav)],
                       check=True, capture_output=True)
        with wave.open(str(wav)) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return pcm.astype(np.float32) / 32768.0


# Whisper "hears" these on silence/noise; treat them as nothing when VAD found no speech.
HALLUCINATIONS = {"you", "thank you", "thank you.", "thanks for watching!", "thanks for watching", "bye", "bye.",
                  ".", "okay.", "oh", "uh", "um", "hmm", "so", "thank you very much."}
SILENT_PEAK = 1e-4  # an all-zero stream means the mic isn't actually delivering audio


def audio_stats(a: np.ndarray, sample_rate: int = 16_000) -> dict:
    if a.size == 0:
        return {"seconds": 0.0, "rms": 0.0, "peak": 0.0}
    return {"seconds": round(a.size / sample_rate, 2), "rms": float(np.sqrt(np.mean(a ** 2))),
            "peak": float(np.max(np.abs(a)))}


def boost(a: np.ndarray, target_peak: float = 0.9, max_gain: float = 40.0) -> tuple[np.ndarray, float]:
    """Remove DC offset and raise quiet recordings toward full scale (feeble voices, far-away mics)."""
    if a.size == 0:
        return a, 1.0
    a = a - float(np.mean(a))
    peak = float(np.max(np.abs(a)))
    if peak < SILENT_PEAK:
        return a.astype(np.float32), 1.0
    gain = min(max_gain, target_peak / peak) if peak < target_peak else 1.0
    return np.clip(a * gain, -1.0, 1.0).astype(np.float32), gain


def save_wav(a: np.ndarray, path: Path, sample_rate: int = 16_000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(a, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())


class Transcriber:
    def __init__(self, model: str = "base.en", agent_name: str = "Korosuke", log: CallLog | None = None,
                 compute_type: str = "int8"):
        self.model_name, self.agent_name, self.log = model, agent_name, log
        self.compute_type = compute_type
        self._model = None
        self.last_stats: dict = {}
        self.debug_wav: Path | None = Path.home() / ".korosuke" / "last_recording.wav"

    @property
    def model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(self.model_name, device="cpu", compute_type=self.compute_type)
        return self._model

    def warm_up(self) -> None:
        self.transcribe(np.zeros(8000, dtype=np.float32))

    def transcribe(self, audio: np.ndarray | str | Path) -> str:
        """audio: float32 mono 16 kHz array, or a path to any audio file."""
        if isinstance(audio, (str, Path)):
            audio = load_audio_file(audio)
        t0 = time.perf_counter()
        stats = audio_stats(audio)
        audio, gain = boost(audio)
        stats["gain"] = round(gain, 1)
        self.last_stats = stats
        if self.debug_wav is not None and audio.size:
            try:
                save_wav(audio, self.debug_wav)
            except OSError:
                pass
        if stats["peak"] < SILENT_PEAK:
            text, mode = "", "silent"
        else:
            # Pass 1: lenient speech filter (quiet voices score low). Pass 2: no filter at all.
            text = self._run(audio, vad=True)
            mode = "vad"
            if not text:
                text, mode = self._run(audio, vad=False), "no-vad"
                if text.lower().strip(" .!?") in {h.strip(" .!?") for h in HALLUCINATIONS}:
                    text = ""
        if self.log:
            self.log.write(kind="stt", model=f"faster-whisper:{self.model_name}", chars=len(text), mode=mode,
                           **{k: round(v, 4) if isinstance(v, float) else v for k, v in stats.items()},
                           latency_ms=round((time.perf_counter() - t0) * 1000, 1))
        return text

    def _run(self, audio: np.ndarray, vad: bool) -> str:
        kw = dict(language="en", beam_size=5, condition_on_previous_text=False, vad_filter=vad,
                  # Biases spelling of the name and common app names toward the right words.
                  initial_prompt=f"Hey {self.agent_name}, open Outlook. Reply to this email. Gmail, Safari, Calculator.")
        if vad:
            kw["vad_parameters"] = {"threshold": 0.2, "min_silence_duration_ms": 500, "speech_pad_ms": 400}
        segments, _ = self.model.transcribe(audio, **kw)
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.9 or vad).strip()
