import pytest

from korosuke.planner import ActionLog, Agent, split_steps
from korosuke.tools.apps import Target, open_verified
from korosuke.tools.email import ContactBook, EmailComposer
from tests.conftest import FakeLLM
from tests.test_email import DRAFT, FakeBackend


@pytest.mark.parametrize("text,steps", [
    ("open safari and then calculate 5 times 6", ["open safari", "calculate 5 times 6"]),
    ("open notes, then open calculator; what is 2 plus 2", ["open notes", "open calculator", "what is 2 plus 2"]),
    ("open safari and calculate 3 times 3", ["open safari", "calculate 3 times 3"]),
    ("email Bob and Alice about lunch", ["email Bob and Alice about lunch"]),
    ("email bob saying I will call then leave", ["email bob saying I will call then leave"]),
    ("open gmail and email bob saying hi and then bye", ["open gmail", "email bob saying hi and then bye"]),
    ("reply to this email saying yes and send it", ["reply to this email saying yes and send it"]),
])
def test_split_steps(text, steps):
    assert split_steps(text) == steps


def test_runs_all_steps_and_logs(make_router, tmp_path):
    log = ActionLog(tmp_path / "a.jsonl")
    agent = Agent(make_router(), log)
    r = agent.handle("open safari and then what is 25 times 4")
    assert r.ok and "1. ✓ [dry-run] open -a Safari" in r.message and "25 * 4 = 100" in r.message
    rows = log.tail()
    assert [x["intent"] for x in rows] == ["open_app", "calculate"]
    assert rows[0]["command"] == "open safari and then what is 25 times 4"


def test_stops_on_failure_and_reports_skipped(make_router, tmp_path):
    agent = Agent(make_router(), ActionLog(tmp_path / "a.jsonl"))
    r = agent.handle("open zzqqxx; open safari")
    assert not r.ok and "skipped: open safari" in r.message


def test_pauses_for_confirmation_then_resumes(make_router, tmp_path, monkeypatch):
    be = FakeBackend()
    llm = FakeLLM({"EmailDraft": DRAFT, "IntentChoice": {"intent": "compose_email"}})
    email = EmailComposer(llm, be, ContactBook(None, use_mac_contacts=False))
    router = make_router(llm, email=email)
    router.dry_run = False
    router._apps = {"safari": "Safari"}
    agent = Agent(router, ActionLog(tmp_path / "a.jsonl"))
    monkeypatch.setattr("korosuke.tools.apps.open_verified", lambda t, dry_run=False: (True, f"Opened {t.value}"))
    r1 = agent.handle("email priya@example.com; open safari")
    assert agent.waiting and agent.queue == ["open safari"] and "(Then: open safari)" in r1.message
    r2 = agent.handle("send")
    assert be.sent == ["101"] and not agent.queue and "Opened Safari" in r2.message


def test_open_verified_retries_once():
    calls, checks = [], iter([False] * 3 + [True])
    ok, msg = open_verified(Target("app", "Notes"), check=lambda a: next(checks, True), wait_s=0.6,
                            opener=lambda t, d: (calls.append(1), (True, "Opened Notes"))[1])
    assert ok and len(calls) == 2 and "after retry" in msg


def test_open_verified_gives_up():
    ok, msg = open_verified(Target("app", "Ghost"), check=lambda a: False, wait_s=0.3,
                            opener=lambda t, d: (True, "Opened Ghost"))
    assert not ok and "isn't running" in msg


def test_is_running_ignores_invisible_characters():
    from korosuke.tools.apps import is_running
    apps = [("\u200eWhatsApp", "/Applications/WhatsApp.app"), ("Notes", "/System/Applications/Notes.app")]
    assert is_running("WhatsApp", apps) and is_running("Notes", apps)
    assert is_running("Docker Desktop", [("Docker", "/Applications/Docker.app/Contents/MacOS/Docker Desktop.app")])
    assert not is_running("Safari", apps)
