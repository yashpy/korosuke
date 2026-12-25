from pathlib import Path

import pytest

from korosuke.tools.email import ContactBook, EmailComposer, reply_instruction
from korosuke.tools.screen import EmailOnScreen, FrontWindow, ScreenReader, parse_native
from tests.conftest import FakeLLM
from tests.test_email import FakeBackend

OCR_TEXT = "Inbox\nPriya Sharma <priya@example.com>\nProject demo\nHi, can we move our demo to 4pm tomorrow?"


def reader(app="Google Chrome", ocr_text=OCR_TEXT, llm=None, runner=None, permission=True):
    return ScreenReader(
        llm=llm, runner=runner or (lambda s: (False, "")),
        window_fn=lambda: FrontWindow(app, "Inbox", 42) if app else None,
        capture_fn=lambda wid, out: out, ocr_fn=lambda p: ocr_text, permission_fn=lambda: permission)


EXTRACTED = {"sender_name": "Priya Sharma", "sender_address": "priya@example.com",
             "subject": "Project demo", "body": "Hi, can we move our demo to 4pm tomorrow?"}


def test_ocr_path_extracts_email():
    ctx = reader(llm=FakeLLM({"EmailOnScreen": EXTRACTED})).read(want_email=True)
    assert ctx.source == "ocr" and ctx.email.sender_address == "priya@example.com"


def test_address_not_on_screen_is_dropped():
    llm = FakeLLM({"EmailOnScreen": {**EXTRACTED, "sender_address": "made.up@example.com"}})
    assert reader(llm=llm).read(want_email=True).email.sender_address is None


def test_mail_app_uses_selected_message_not_ocr():
    raw = "Bob Lee <bob@x.com>\nLunch\nAre you free at noon?"
    ctx = reader(app="Mail", runner=lambda s: (True, raw), ocr_text="SHOULD NOT BE USED").read(want_email=True)
    assert ctx.source == "mail" and ctx.email.sender_address == "bob@x.com" and ctx.email.subject == "Lunch"


def test_missing_permission_raises():
    with pytest.raises(PermissionError):
        reader(permission=False).read()


def test_no_window():
    assert reader(app=None).read().source == "none"


def test_parse_native_handles_empty():
    assert parse_native("") is None


@pytest.mark.parametrize("text,what", [
    ("reply to this email saying I can attend", "I can attend"),
    ("give the person a reply that I'm busy", "I'm busy"),
    ("reply and tell them 4pm works", "4pm works"),
    ("reply to this email", None),
])
def test_reply_instruction(text, what):
    assert reply_instruction(text) == what


# ---------------------------------------------------------------- router flow
@pytest.fixture
def reply_router(make_router):
    be = FakeBackend()
    llm = FakeLLM({"EmailOnScreen": EXTRACTED, "ReplyDraft": {"body": "Hi Priya,\n\n4pm tomorrow works.\n\nThanks"},
                   "IntentChoice": {"intent": "reply_email"}})
    email = EmailComposer(llm, be, ContactBook(None, use_mac_contacts=False))
    router = make_router(llm, email=email, screen=reader(llm=llm))
    router.dry_run = False
    return router, be


def test_reply_with_content_drafts_and_waits(reply_router):
    router, be = reply_router
    r = router.handle("reply to this email saying 4pm tomorrow works")
    assert r.intent == "reply_email" and r.data["awaiting_confirmation"]
    to, subject, body = be.created[0]
    assert to == ["priya@example.com"] and subject == "Re: Project demo" and "4pm" in body
    assert be.sent == []
    router.handle("send")
    assert be.sent == ["101"]


def test_reply_without_content_asks_what_to_say(reply_router):
    router, be = reply_router
    r = router.handle("reply to this email")
    assert "What should I say" in r.message and be.created == []
    r2 = router.handle("tell her 4pm tomorrow works")
    assert r2.intent == "reply_email" and be.created and be.sent == []


def test_reply_question_can_be_cancelled(reply_router):
    router, be = reply_router
    router.handle("reply to this email")
    assert router.handle("never mind").message == "Okay, no reply." and be.created == []


def test_reply_when_no_email_visible(make_router):
    llm = FakeLLM({"EmailOnScreen": {"body": None, "subject": None}, "IntentChoice": {"intent": "reply_email"}})
    email = EmailComposer(llm, FakeBackend(), ContactBook(None, use_mac_contacts=False))
    r = make_router(llm, email=email, screen=reader(llm=llm, ocr_text="Just a news site")).handle("reply to this email")
    assert not r.ok and "don't see an open email" in r.message


def test_real_vision_ocr(tmp_path):
    """Render text to PNG with Quick Look, OCR it with Apple Vision."""
    import shutil
    import subprocess
    if not shutil.which("qlmanage"):
        pytest.skip("macOS only")
    from korosuke.tools.screen import ocr
    src = tmp_path / "mail.txt"
    src.write_text("From: Priya Sharma <priya@example.com>\nSubject: Project demo\n\nCan we move the demo to 4pm?\n")
    subprocess.run(["qlmanage", "-t", "-s", "1000", "-o", str(tmp_path), str(src)], capture_output=True)
    text = ocr(Path(str(src) + ".png"))
    assert "priya@example.com" in text and "4pm" in text
