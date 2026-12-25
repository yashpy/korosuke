"""UI state shared between background threads (voice) and the menu bar (main thread). No GUI imports."""
import threading
from dataclasses import dataclass, field

ICONS = {"idle": "🐱", "listening": "🎙", "thinking": "💭", "waiting": "❓", "error": "⚠️", "paused": "⏸"}


@dataclass
class UiState:
    status: str = "idle"
    heard: str = ""
    result: str = ""
    history: list[str] = field(default_factory=list)
    version: int = 0  # bumps on every change so the UI redraws only when needed
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def update(self, state: str, detail: str = "", waiting: bool = False) -> None:
        with self._lock:
            if state == "heard":
                self.heard, self.status = detail, "thinking"
            elif state == "result":
                self.result = detail
                self.history = ([detail.splitlines()[0][:80]] + self.history)[:8]
                self.status = "waiting" if waiting else ("error" if detail.startswith("·") else "idle")
            else:
                self.status = state
            self.version += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {"status": self.status, "icon": ICONS.get(self.status, "🐱"), "heard": self.heard,
                    "result": self.result, "history": list(self.history), "version": self.version}


def short(text: str, n: int = 60) -> str:
    line = text.splitlines()[0] if text else ""
    return line if len(line) <= n else line[: n - 1] + "…"
