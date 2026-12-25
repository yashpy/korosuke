"""Routines: run a command on a schedule via macOS launchd (survives reboots, no app needs to stay open).

"every morning at 8 summarize unread mail and today's meetings" -> routine 'morning-brief', 08:00 daily,
command "summarize my unread emails; what meetings do I have today". Output: notification + spoken + saved file.
"""
import datetime as dt
import json
import os
import plistlib
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from .schemas import Result

LABEL_PREFIX = "com.korosuke.routine."


@dataclass
class Routine:
    name: str
    hour: int
    minute: int
    days: str  # "daily" | "weekdays"
    command: str

    @property
    def when(self) -> str:
        t = dt.time(self.hour, self.minute).strftime("%-I:%M %p")
        return f"{'every day' if self.days == 'daily' else 'weekdays'} at {t}"


def parse_schedule(text: str) -> tuple[int, int, str]:
    t = text.lower()
    days = "weekdays" if re.search(r"\bweekdays?\b|\bevery weekday\b|monday (?:to|through) friday", t) else "daily"
    m = (re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)", t)
         or re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?(?:\s*o'?clock)?\b", t))
    if not m:
        hour, minute = (19, 0) if re.search(r"\bevening|tonight|night\b", t) else (8, 0)
        return hour, minute, days
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    ampm = (m.group(3) or "") if m.lastindex and m.lastindex >= 3 else ""
    if ampm.startswith("p") and hour < 12:
        hour += 12
    elif ampm.startswith("a") and hour == 12:
        hour = 0
    elif not ampm and hour < 12 and re.search(r"\bevening|tonight|night|afternoon\b", t):
        hour += 12
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"bad time in {text!r}")
    return hour, minute, days


def brief_command(text: str) -> str:
    t = text.lower()
    mail = bool(re.search(r"\b(e-?mails?|mail|inbox|messages)\b", t))
    cal = bool(re.search(r"\b(meetings?|calendar|schedule|events?|agenda)\b", t))
    parts = []
    if mail or not cal:
        parts.append("summarize my unread emails")
    if cal or not mail:
        parts.append("what meetings do I have today")
    return "; ".join(parts)


class RoutineStore:
    def __init__(self, path: Path):
        self.path = path

    def all(self) -> dict[str, Routine]:
        if not self.path.exists():
            return {}
        return {k: Routine(**v) for k, v in json.loads(self.path.read_text()).items()}

    def save(self, r: Routine) -> None:
        data = {k: asdict(v) for k, v in self.all().items()}
        data[r.name] = asdict(r)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2))

    def remove(self, name: str) -> bool:
        data = {k: asdict(v) for k, v in self.all().items()}
        if data.pop(name, None) is None:
            return False
        self.path.write_text(json.dumps(data, indent=2))
        return True


def plist_bytes(r: Routine, python: str, project_dir: str, log_dir: Path) -> bytes:
    if r.days == "weekdays":
        interval = [{"Weekday": d, "Hour": r.hour, "Minute": r.minute} for d in range(1, 6)]
    else:
        interval = {"Hour": r.hour, "Minute": r.minute}
    return plistlib.dumps({
        "Label": LABEL_PREFIX + r.name,
        "ProgramArguments": [python, "-m", "korosuke", "--run-routine", r.name],
        "WorkingDirectory": project_dir,
        "StartCalendarInterval": interval,
        "StandardOutPath": str(log_dir / f"routine-{r.name}.log"),
        "StandardErrorPath": str(log_dir / f"routine-{r.name}.log"),
        "EnvironmentVariables": {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"},
    })


class LaunchdScheduler:
    def __init__(self, agents_dir: Path | None = None, log_dir: Path | None = None, run=subprocess.run,
                 python: str = sys.executable, project_dir: str | None = None):
        self.dir = agents_dir or Path.home() / "Library" / "LaunchAgents"
        self.log_dir = log_dir or Path.home() / ".korosuke" / "logs"
        self.run, self.python = run, python
        self.project_dir = project_dir or str(Path(__file__).resolve().parent.parent)

    def plist_path(self, name: str) -> Path:
        return self.dir / f"{LABEL_PREFIX}{name}.plist"

    def install(self, r: Routine) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        p = self.plist_path(r.name)
        domain = f"gui/{os.getuid()}"
        if p.exists():
            self.run(["launchctl", "bootout", domain, str(p)], capture_output=True)
        p.write_bytes(plist_bytes(r, self.python, self.project_dir, self.log_dir))
        self.run(["launchctl", "bootstrap", domain, str(p)], capture_output=True, check=False)
        return p

    def uninstall(self, name: str) -> bool:
        p = self.plist_path(name)
        if not p.exists():
            return False
        self.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(p)], capture_output=True)
        p.unlink()
        return True


def notify(title: str, text: str) -> None:
    def q(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    subprocess.run(["osascript", "-e", f"display notification {q(text[:220])} with title {q(title)}"],
                   capture_output=True, check=False)


def run_routine(agent, r: Routine, briefs_dir: Path, title: str = "Korosuke") -> Result:
    res = agent.handle(r.command)
    briefs_dir.mkdir(parents=True, exist_ok=True)
    out = briefs_dir / f"{dt.date.today().isoformat()}-{r.name}.md"
    out.write_text(f"# {r.name} — {dt.datetime.now():%Y-%m-%d %H:%M}\n\n{res.message}\n", encoding="utf-8")
    res.data["brief_file"] = str(out)
    return res
