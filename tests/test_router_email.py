import time

import pytest

from korosuke.tools.email import ContactBook, EmailComposer
from tests.conftest import FakeLLM
from tests.test_email import DRAFT, FakeBackend


@pytest.fixture
def setup(make_router, tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"priya": "priya@example.com"}')
    be = FakeBackend()
    llm = FakeLLM({"EmailDraft": DRAFT, "IntentChoice": {"intent": "compose_email"}})
    email = EmailComposer(llm, be, ContactBook(p, use_mac_contacts=False))
    router = make_router(llm, email=email)
    router.dry_run = False  # exercise the real send path against the fake backend
    return router, be


def test_compose_then_send(setup):
    router, be = setup
    r1 = router.handle("send an email to priya saying I will be late")
    assert r1.intent == "compose_email" and r1.data["awaiting_confirmation"] and be.sent == []
    r2 = router.handle("yes, send it")
    assert r2.ok and be.sent == ["101"] and router.pending is None


def test_compose_then_cancel(setup):
    router, be = setup
    router.handle("email priya that I will be late")
    r = router.handle("no, don't send it")
    assert r.ok and "not sent" in r.message.lower() and be.sent == [] and router.pending is None


def test_other_command_keeps_draft_waiting(setup):
    router, be = setup
    router.handle("email priya that I will be late")
    r = router.handle("what is 25 times 4")
    assert r.data["value"] == 100 and "still waiting" in r.message.lower()
    assert router.handle("send").ok and be.sent == ["101"]


def test_new_compose_command_is_not_a_confirmation(setup):
    router, be = setup
    router.handle("email priya that I will be late")
    router.handle("send an email to priya saying never mind")
    assert be.sent == []  # second compose replaced the pending draft; nothing sent


def test_confirmation_expires(setup):
    router, be = setup
    router.handle("email priya that I will be late")
    router.pending.created = time.time() - 10_000
    r = router.handle("send")
    assert be.sent == [] and "NOT sent" in r.message and r.intent == "compose_email"


def test_yes_without_pending(setup):
    router, be = setup
    r = router.handle("yes send it")
    assert not r.ok and be.sent == []


def test_send_failure_reported(setup):
    router, be = setup
    be.send_ok = False
    router.handle("email priya that I will be late")
    r = router.handle("send")
    assert not r.ok and "press Send" in r.message


def test_dry_run_never_sends(setup):
    router, be = setup
    router.dry_run = True
    router.handle("email priya that I will be late")
    r = router.handle("send")
    assert r.message.startswith("[dry-run] would send") and be.sent == []
