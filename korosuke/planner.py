"""Multi-step commands: split -> run each step -> verify -> pause on confirmations -> resume.

"open safari and then calculate 5 times 6"  -> 2 steps
"email Bob and Alice about lunch"            -> 1 step (no action verb after "and")
A step that needs your answer (send? / what should I say?) pauses the plan; the rest resumes after you answer.
"""
import json
import re
import time
from pathlib import Path

from .router import Router
from .schemas import Result

_HARD_SPLIT = re.compile(r"\s*(?:,?\s*\band then\b|,?\s*\bthen\b|;|,?\s*\bafter that\b|,?\s*\bafterwards\b|,?\s*\band also\b)\s*",
                         re.IGNORECASE)
_VERBS = ("open", "launch", "start", "go to", "switch to", "close", "calculate", "compute", "what is", "what's",
          "how much", "add", "multiply", "divide", "subtract", "email", "send", "write", "compose", "draft", "mail",
          "reply", "respond", "summarize", "summarise", "read", "check", "show", "tell me", "remind", "remember",
          "schedule", "set up", "give me")
_SOFT_SPLIT = re.compile(r"\s*,?\s+and\s+(?=(?:" + "|".join(re.escape(v) for v in _VERBS) + r")\b)", re.IGNORECASE)


_CONTENT = re.compile(r"\b(?:saying|that|telling|to say|letting (?:him|her|them) know)\b|[\"“]", re.IGNORECASE)


def split_steps(text: str) -> list[str]:
    """Split only before the first message-content marker, so dictated email text is never cut up."""
    m = _CONTENT.search(text)
    head, tail = (text[:m.start()], text[m.start():]) if m else (text, "")
    parts = [p.strip(" ,.") for p in _HARD_SPLIT.split(head) if p and p.strip(" ,.")]
    if tail:
        parts = (parts[:-1] + [(parts[-1] + " " if parts else "") + tail.strip()]) if parts else [tail.strip()]
    return _soft(parts) or [text.strip()]


def _soft(parts: list[str]) -> list[str]:
    out: list[str] = []
    for p in parts:
        m = _CONTENT.search(p)
        if m:  # soft-split only the part before the message content
            pre = [q.strip(" ,.") for q in _SOFT_SPLIT.split(p[:m.start()]) if q.strip(" ,.")]
            out += pre[:-1] + [(pre[-1] + " " if pre else "") + p[m.start():].strip()]
        else:
            out += [q.strip(" ,.") for q in _SOFT_SPLIT.split(p) if q.strip(" ,.")]
    return out


class ActionLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path

    def write(self, command: str, step: str, res: Result) -> None:
        rec = {"ts": time.time(), "command": command, "step": step, "intent": res.intent, "ok": res.ok,
               "message": res.message[:300], "source": (res.data.get("decision") or {}).get("source")}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def tail(self, n: int = 20) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines()[-n:]]


class Agent:
    """What the CLI, voice and menu bar talk to. Same `handle()` interface as Router."""

    def __init__(self, router: Router, log: ActionLog | None = None):
        self.router, self.log = router, log
        self.queue: list[str] = []
        self._command = ""

    @property
    def pending(self):
        return self.router.pending

    @property
    def waiting(self) -> bool:
        return self.router.expects is not None

    @property
    def expects(self) -> str | None:
        return self.router.expects

    def handle(self, text: str) -> Result:
        if self.waiting:  # answer to a question: let the router consume it, then resume the plan
            first = self._run_step(text)
            return self._run_queue([first]) if self.queue and not self.waiting else first
        self._command = text
        steps = split_steps(text)
        if len(steps) == 1:
            return self._run_step(steps[0])
        self.queue = steps
        return self._run_queue([])

    def _run_step(self, step: str) -> Result:
        res = self.router.handle(step)
        if self.log:
            self.log.write(self._command or step, step, res)
        return res

    def _run_queue(self, done: list[Result]) -> Result:
        results = list(done)
        while self.queue:
            step = self.queue.pop(0)
            res = self._run_step(step)
            results.append(res)
            if self.waiting:
                break  # needs the user's answer; queue resumes on the next handle()
            if not res.ok:
                skipped, self.queue = self.queue, []
                if skipped:
                    res.message += "\nStopped here; skipped: " + "; ".join(skipped)
                break
        return self._combine(results)

    def _combine(self, results: list[Result]) -> Result:
        if len(results) == 1 and not self.queue:
            return results[0]
        lines = [f"{i}. {'✓' if r.ok else '·'} {r.message}" for i, r in enumerate(results, 1)]
        if self.queue:
            lines.append(f"(Then: {'; '.join(self.queue)})")
        speak = " ".join(filter(None, [(r.data.get("speak") or "") for r in results[-2:]])) or None
        last = results[-1]
        return Result(ok=all(r.ok for r in results), intent=last.intent, message="\n".join(lines),
                      data={"steps": [r.model_dump() for r in results], **({"speak": speak} if speak else {})})
