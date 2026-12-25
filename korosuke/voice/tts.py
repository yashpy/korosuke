"""Text-to-speech via macOS `say`. Non-blocking; interrupted when you start talking again."""
import re
import shutil
import subprocess

from ..schemas import Result


def speech_text(res: Result) -> str:
    """Short, speakable version of a result. Deterministic, no LLM."""
    if res.data.get("speak"):
        return res.data["speak"]
    if res.intent == "calculate" and res.ok:
        return f"That's {res.data.get('value_text', '')}".strip()
    if res.intent == "open_app" and res.ok:
        target = res.data.get("target", {})
        if target.get("kind") == "url":
            site = re.sub(r"^https?://(www\.)?", "", target.get("value", "")).split("/")[0]
            return f"Opening {site}"
        return f"Opening {target.get('value', 'it')}"
    msg = res.message.split("\n")[0] if res.intent != "help" else res.message
    msg = re.sub(r"\[dry-run\]\s*", "", msg)
    return re.sub(r"[`*_#>✓·]", "", msg).strip()


class Speaker:
    def __init__(self, voice: str = "", rate: int = 190, enabled: bool = True):
        self.voice, self.rate = voice, rate
        self.enabled = enabled and shutil.which("say") is not None
        self._proc: subprocess.Popen | None = None

    def command(self, text: str) -> list[str]:
        cmd = ["say", "-r", str(self.rate)]
        if self.voice:
            cmd += ["-v", self.voice]
        return cmd + ["--", text]

    def say(self, text: str) -> None:
        self.stop()
        if self.enabled and text:
            self._proc = subprocess.Popen(self.command(text), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = None

    def wait(self) -> None:
        if self._proc:
            self._proc.wait()


def chime(name: str = "Tink") -> None:
    """Short system sound as listening feedback."""
    path = f"/System/Library/Sounds/{name}.aiff"
    if shutil.which("afplay"):
        subprocess.Popen(["afplay", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
