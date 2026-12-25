import datetime as dt
import plistlib

import pytest

from korosuke.memory import MemoryStore
from korosuke.routines import LaunchdScheduler, Routine, RoutineStore, brief_command, parse_schedule, plist_bytes
from korosuke.embeddings import HashingEmbedder
from korosuke.tools.calendar import CalendarService, Event, GoogleCalendarSource, day_window
from korosuke.tools.email import ContactBook, EmailComposer
from tests.conftest import FakeLLM
from tests.test_email import DRAFT, FakeBackend

NOW = dt.datetime(2026, 12, 23, 9, 30)


class FakeCal:
    def __init__(self, name, events, fail=False):
        self.name, self._e, self.fail = name, events, fail
    def events(self, start, end):
        if self.fail:
            raise PermissionError("denied")
        return [e for e in self._e if start <= e.start < end]


def ev(src, title, h, m=0, mins=30, day=23, all_day=False):
    s = dt.datetime(2026, 12, day, h, m)
    return Event(src, title, s, s + dt.timedelta(minutes=mins), all_day)


# ---------------------------------------------------------------- calendar
def test_day_window():
    assert day_window("what's on tomorrow", NOW)[0] == "tomorrow"
    label, s, e = day_window("today", NOW)
    assert label == "today" and s == dt.datetime(2026, 12, 23) and e == dt.datetime(2026, 12, 24)


def test_calendar_merges_dedupes_sorts():
    a = FakeCal("iCloud", [ev("iCloud", "Standup", 10), ev("iCloud", "Holiday", 0, all_day=True, mins=1440)])
    b = FakeCal("Google", [ev("Google", "standup", 10), ev("Google", "1:1 with Priya", 14), ev("Google", "Breakfast", 8)])
    r = CalendarService([a, b]).report("today", now=NOW)
    assert r.data["count"] == 4  # duplicate standup removed
    lines = r.message.splitlines()[1:]
    assert lines[0].startswith("• all day  Holiday") and "Breakfast" in lines[1] and "(done)" in lines[1]
    assert "Next: Standup at 10 AM" in r.data["speak"]


def test_calendar_tomorrow_and_errors():
    svc = CalendarService([FakeCal("bad", [], fail=True), FakeCal("ok", [ev("ok", "Demo", 16, day=24)])])
    r = svc.report("tomorrow", now=NOW)
    assert "Demo" in r.message and "Couldn't read: bad" in r.message


def test_google_calendar_parsing():
    class Svc:
        def events(self): return self
        def list(self, **kw):
            class X:
                def execute(_):
                    return {"items": [{"summary": "Lab", "start": {"dateTime": "2026-12-23T15:00:00-07:00"},
                                       "end": {"dateTime": "2026-12-23T16:00:00-07:00"}},
                                      {"summary": "Break", "start": {"date": "2026-12-23"}, "end": {"date": "2026-12-24"}}]}
            return X()
    out = GoogleCalendarSource("Google:me", Svc()).events(dt.datetime(2026, 12, 23), dt.datetime(2026, 12, 24))
    assert [e.title for e in out] == ["Lab", "Break"] and out[1].all_day


# ---------------------------------------------------------------- routines
@pytest.mark.parametrize("text,expected", [
    ("every morning summarize unread mail", (8, 0, "daily")),
    ("every day at 7:30 brief me", (7, 30, "daily")),
    ("every weekday at 9am give me my inbox", (9, 0, "weekdays")),
    ("every evening at 6 summary", (18, 0, "daily")),
    ("each day at 12 pm", (12, 0, "daily")),
])
def test_parse_schedule(text, expected):
    assert parse_schedule(text) == expected


def test_brief_command():
    assert brief_command("every morning summarize unread mail and today's meetings") == \
        "summarize my unread emails; what meetings do I have today"
    assert brief_command("every morning read my inbox") == "summarize my unread emails"
    assert brief_command("daily agenda at 8") == "what meetings do I have today"


def test_plist_daily_and_weekdays(tmp_path):
    p = plistlib.loads(plist_bytes(Routine("morning-brief", 8, 0, "daily", "x"), "/py", "/proj", tmp_path))
    assert p["Label"] == "com.korosuke.routine.morning-brief"
    assert p["ProgramArguments"] == ["/py", "-m", "korosuke", "--run-routine", "morning-brief"]
    assert p["StartCalendarInterval"] == {"Hour": 8, "Minute": 0}
    w = plistlib.loads(plist_bytes(Routine("w", 9, 15, "weekdays", "x"), "/py", "/proj", tmp_path))
    assert [d["Weekday"] for d in w["StartCalendarInterval"]] == [1, 2, 3, 4, 5]


def test_scheduler_install_uninstall(tmp_path):
    calls = []
    sch = LaunchdScheduler(tmp_path / "LA", tmp_path / "logs", run=lambda cmd, **kw: calls.append(cmd))
    path = sch.install(Routine("morning-brief", 8, 0, "daily", "x"))
    assert path.exists() and calls[-1][:2] == ["launchctl", "bootstrap"]
    assert sch.uninstall("morning-brief") and not path.exists() and calls[-1][:2] == ["launchctl", "bootout"]


def _router8(make_router, tmp_path, llm=None):
    calls = []
    r = make_router(llm or FakeLLM({"IntentChoice": {"intent": "morning_brief"}}),
                    routines=RoutineStore(tmp_path / "r.json"),
                    scheduler=LaunchdScheduler(tmp_path / "LA", tmp_path / "logs", run=lambda c, **k: calls.append(c)),
                    calendar=CalendarService([FakeCal("c", [ev("c", "Standup", 23, day=dt.date.today().day)])]),
                    memory=MemoryStore(tmp_path / "m.json", tmp_path / "contacts.json", HashingEmbedder()))
    r.dry_run = False
    return r, calls


def test_routine_requires_confirmation(make_router, tmp_path):
    r, calls = _router8(make_router, tmp_path)
    res = r.handle("every morning summarize unread mail and today's meetings")
    assert "Say 'yes'" in res.message and calls == [] and not (tmp_path / "LA").exists()
    done = r.handle("yes")
    assert done.ok and "morning-brief" in done.message and calls and r.routines.all()["morning-brief"].hour == 8


def test_routine_cancel(make_router, tmp_path):
    r, calls = _router8(make_router, tmp_path)
    r.handle("every morning summarize unread mail and today's meetings")
    assert r.handle("no").message == "Okay, no routine created." and calls == [] and r.routines.all() == {}


def test_routine_dry_run(make_router, tmp_path):
    r, calls = _router8(make_router, tmp_path)
    r.dry_run = True
    r.handle("every morning summarize unread mail and today's meetings")
    assert r.handle("yes").message.startswith("[dry-run] would create") and calls == []


# ---------------------------------------------------------------- memory
def test_memory_contact_feeds_email(make_router, tmp_path):
    r, _ = _router8(make_router, tmp_path)
    res = r.handle("remember that my professor's email is lee@school.edu")
    assert res.ok and "use it when you email" in res.message
    book = ContactBook(tmp_path / "contacts.json", use_mac_contacts=False)
    assert book.lookup("my professor") == ["lee@school.edu"]


def test_memory_name_and_preferences_reach_drafts(tmp_path):
    mem = MemoryStore(tmp_path / "m.json", tmp_path / "c.json", HashingEmbedder())
    mem.remember("remember my name is Alex")
    mem.remember("remember I prefer short emails")
    seen = []
    class SpyLLM(FakeLLM):
        def structured(self, system, prompt, schema):
            seen.append(system)
            return super().structured(system, prompt, schema)
    c = EmailComposer(SpyLLM({"EmailDraft": DRAFT}), FakeBackend(), ContactBook(None, use_mac_contacts=False))
    c.memory = mem
    c.draft("email priya that I'm late")
    assert "Alex" in seen[0] and "I prefer short emails" in seen[0]


def test_recall_and_forget(make_router, tmp_path):
    r, _ = _router8(make_router, tmp_path)
    r.handle("remember I prefer short emails")
    r.handle("remember my manager is Priya")
    assert "I remember:" in r.handle("what do you remember").message
    assert "manager is Priya" in r.handle("do you remember my manager").message
    assert r.handle("forget that I prefer short emails").ok
    assert [m.text for m in r.memory.all()] == ["my manager is Priya"]


def test_run_brief_combines(make_router, tmp_path):
    from tests.test_inbox import FakeSource, mm
    from korosuke.tools.inbox import InboxService
    r, _ = _router8(make_router, tmp_path, FakeLLM({"IntentChoice": {"intent": "run_brief"}}))
    r.inbox = InboxService([FakeSource("a", [mm("a", 1, "Bob", "Lunch?")])], None)
    res = r.handle("brief me")
    assert "— Mail —" in res.message and "— Calendar —" in res.message and "Standup" in res.message
