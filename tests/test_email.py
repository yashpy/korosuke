import json

import pytest

from korosuke.confirm import classify_reply
from korosuke.tools.email import (
    AppleMailBackend, ContactBook, EmailComposer, EmailDraft, OutlookBackend, WebComposeBackend, as_quote,
    clean_body, draft_issues, extract_recipients, pick_backend, resolve_recipients, subject_from_request,
)
from tests.conftest import FakeLLM


# ---------------------------------------------------------------- fakes
class FakeBackend:
    name, can_send = "FakeMail", True

    def __init__(self, create_ok=True, send_ok=True):
        self.created, self.sent = [], []
        self.create_ok, self.send_ok = create_ok, send_ok

    def create(self, to, subject, body):
        self.created.append((to, subject, body))
        return (True, "101") if self.create_ok else (False, "scripting not supported")

    def send(self, handle):
        self.sent.append(handle)
        return (True, "") if self.send_ok else (False, "offline")


@pytest.fixture
def book(tmp_path):
    p = tmp_path / "contacts.json"
    p.write_text(json.dumps({"Priya": "priya@example.com", "professor": "prof@example.edu"}))
    return ContactBook(p, use_mac_contacts=False)


DRAFT = {"recipients": ["Priya"], "subject": "Running late", "body": "Hi Priya,\n\nI will be 10 minutes late.\n\nThanks"}


def composer(book, backend, answers=None, dry_run=False):
    return EmailComposer(FakeLLM({"EmailDraft": answers or DRAFT}), backend, book, dry_run=dry_run)


# ---------------------------------------------------------------- confirmation words
@pytest.mark.parametrize("text", ["send", "Yes, send it.", "go ahead and send", "okay send the email", "yes",
                                  "send it now please", "confirm", "looks good send"])
def test_confirm_words(text):
    assert classify_reply(text) == "confirm"


@pytest.mark.parametrize("text", ["no", "cancel", "don't send it", "wait", "not yet", "no, send it", "hold on"])
def test_cancel_words_and_negation_wins(text):
    assert classify_reply(text) == "cancel"


@pytest.mark.parametrize("text", ["send an email to bob", "sending", "what is 2 plus 2", "open safari", ""])
def test_not_an_answer(text):
    assert classify_reply(text) is None


# ---------------------------------------------------------------- recipients
@pytest.mark.parametrize("text,who", [
    ("send an email to priya.sharma@example.com saying I will be late", ["priya.sharma@example.com"]),
    ("email my professor that I need an extension", ["my professor"]),
    ("write an email to john", ["john"]),
    ("compose a new message to sarah", ["sarah"]),
    ("send a mail to Priya and Raj about the demo", ["Priya", "Raj"]),
    ("mail Bob, Alice and Carol about lunch", ["Bob", "Alice", "Carol"]),
    ("message dad to call me", ["dad"]),
    ("send email to Dr. Smith about grades", ["Dr. Smith"]),
    ("draft an email", []),
])
def test_extract_recipients(text, who):
    assert extract_recipients(text) == who


def test_contacts_local_and_role_prefix(book):
    assert book.lookup("my professor") == ["prof@example.edu"]
    assert book.lookup("PRIYA") == ["priya@example.com"]
    assert book.lookup("x@y.com") == ["x@y.com"]
    assert book.lookup("nobody") == []


def test_mac_contacts_lookup_parses_and_dedupes(tmp_path):
    seen = []
    def runner(script):
        seen.append(script)
        return True, "raj@a.com\nRAJ@a.com\nnot-an-email"
    b = ContactBook(None, use_mac_contacts=True, runner=runner)
    assert b.lookup("Raj") == ["raj@a.com"]
    assert 'whose name contains "raj"' in seen[0]


def test_resolve_marks_missing_and_ambiguous():
    b = ContactBook(None, use_mac_contacts=True, runner=lambda s: (True, "a@x.com\nb@x.com") if '"sam"' in s else (True, ""))
    r = resolve_recipients(["Sam", "Zed", "z@z.com"], b)
    assert r.addresses == ["z@z.com"] and r.missing == ["Zed"] and r.ambiguous == {"Sam": ["a@x.com", "b@x.com"]}
    assert not r.complete


# ---------------------------------------------------------------- AppleScript generation
def test_quote_escapes():
    assert as_quote('say "hi" \\ bye') == '"say \\"hi\\" \\\\ bye"'


def test_outlook_script_escapes_and_html():
    s = OutlookBackend.create_script(["a@b.com"], 'Re: "plan"', "x < y\nline2")
    assert 'subject:"Re: \\"plan\\""' in s
    assert "x &lt; y<br>line2" in s
    assert '{email address:{address:"a@b.com"}}' in s
    assert "send" not in s  # creating never sends


def test_send_scripts_reject_injection():
    with pytest.raises(ValueError):
        OutlookBackend.send_script('1) & do shell script "rm -rf ~"')
    with pytest.raises(ValueError):
        AppleMailBackend.send_script("1 or true")
    assert AppleMailBackend.send_script("42").count("send m") == 1


def test_web_compose_url_encodes():
    opened = []
    w = WebComposeBackend("gmail_web", opener=opened.append)
    ok, url = w.create(["a@b.com"], "Hi & bye", "line 1\nline 2")
    assert ok and opened == [url]
    assert "su=Hi%20%26%20bye" in url and "body=line%201%0Aline%202" in url
    assert not w.can_send


def test_pick_backend():
    assert isinstance(pick_backend("auto", {"microsoft outlook": "Microsoft Outlook"}), OutlookBackend)
    assert isinstance(pick_backend("auto", {}), WebComposeBackend)
    assert isinstance(pick_backend("mail", {}), AppleMailBackend)


# ---------------------------------------------------------------- draft quality guards
def test_clean_body_removes_placeholders():
    assert clean_body("Hi [Name],\n\nThanks\n[Your Name]") == "Hi,\n\nThanks"


def test_draft_issues_detects_script_and_invented_facts():
    d = EmailDraft(recipients=[], subject="迟到", body="I need it by next week.")
    issues = draft_issues("tell priya I am late", d)
    assert any("English" in i for i in issues) and any("next week" in i for i in issues)
    ok = EmailDraft(recipients=[], subject="Late", body="I will be 10 minutes late.")
    assert draft_issues("tell priya I will be 10 minutes late", ok) == []


def test_subject_from_request():
    assert subject_from_request("email priya saying I will be late") == "I will be late"


# ---------------------------------------------------------------- composer
def test_compose_creates_draft_and_never_sends(book):
    be = FakeBackend()
    res, pending = composer(book, be).compose("email priya that I will be 10 minutes late")
    assert res.ok and be.created == [(["priya@example.com"], "Running late", DRAFT["body"])]
    assert be.sent == [] and pending is not None and pending.handle == "101"
    assert "Should I send it?" in res.data["speak"]


def test_compose_retries_once_on_bad_draft(book):
    class SeqLLM:
        def __init__(self): self.n = 0
        def structured(self, system, prompt, schema):
            self.n += 1
            if self.n == 1:
                return schema.model_validate({"recipients": [], "subject": "迟到", "body": "Late by next week"})
            return schema.model_validate(DRAFT)
    llm = SeqLLM()
    res, _ = EmailComposer(llm, FakeBackend(), book).compose("email priya that I will be 10 minutes late")
    assert llm.n == 2 and res.data["subject"] == "Running late" and res.data["issues"] == []


def test_compose_without_address_cannot_be_voice_sent(book):
    res, pending = composer(book, FakeBackend(), {**DRAFT, "recipients": ["Zed"]}).compose("email zed saying hello")
    assert res.ok and pending is None and res.data["missing"] == ["zed"]


def test_outlook_failure_falls_back_to_web(book, monkeypatch):
    opened = []
    monkeypatch.setattr("korosuke.tools.email.subprocess.run", lambda cmd, check=False: opened.append(cmd))
    be = OutlookBackend(runner=lambda s: (False, "New Outlook: AppleScript not supported"))
    res, pending = composer(book, be).compose("email priya that I will be late")
    assert res.ok and res.data["backend"] == "Outlook on the web" and pending is None
    assert opened and opened[0][1].startswith("https://outlook.office.com/mail/deeplink/compose?")


def test_no_llm_means_no_draft(book):
    res, pending = EmailComposer(None, FakeBackend(), book).compose("email priya hi")
    assert not res.ok and pending is None
