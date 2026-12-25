from korosuke.tools.inbox import GmailSource, InboxService, MailMessage
from tests.conftest import FakeLLM


class _Exec:
    def __init__(self, v): self.v = v
    def execute(self): return self.v


class FakeGmailService:
    """Mimics googleapiclient's users().messages().list/get(...).execute() chain."""
    def __init__(self, msgs): self.msgs = msgs; self.list_q = None
    def users(self): return self
    def messages(self): return self
    def list(self, userId, q, maxResults):
        self.list_q = q
        return _Exec({"messages": [{"id": m["id"]} for m in self.msgs[:maxResults]]})
    def get(self, userId, id, format, metadataHeaders):
        m = next(x for x in self.msgs if x["id"] == id)
        return _Exec({"id": id, "snippet": m["snippet"], "payload": {"headers": [
            {"name": "From", "value": m["from"]}, {"name": "Subject", "value": m["subject"]},
            {"name": "Date", "value": "Mon, 1 Jan"}]}})


class FakeSource:
    def __init__(self, account, msgs, fail=False):
        self.account, self.msgs, self.fail = account, msgs, fail
    def unread(self, limit):
        if self.fail:
            raise RuntimeError("token revoked")
        return self.msgs[:limit]


def mm(acct, i, sender, subject, snippet=""):
    return MailMessage(acct, str(i), sender, f"{sender.lower()}@x.com", subject, "", snippet)


def test_gmail_source_parses_headers():
    svc = FakeGmailService([{"id": "a1", "from": '"Priya Sharma" <priya@x.com>', "subject": "Demo", "snippet": "Can we move it?"}])
    msgs = GmailSource("school", svc).unread(10)
    assert svc.list_q == "is:unread in:inbox"
    assert msgs[0].sender == "Priya Sharma" and msgs[0].sender_address == "priya@x.com"
    assert msgs[0].subject == "Demo" and msgs[0].account == "school"


def test_report_counts_per_account_and_summarises():
    srcs = [FakeSource("personal", [mm("personal", 1, "Bob", "Lunch?")]),
            FakeSource("school", [mm("school", 2, "Prof", "Grades"), mm("school", 3, "TA", "Lab moved")])]
    llm = FakeLLM({"InboxSummary": {"items": [
        {"index": 1, "gist": "Bob asks about lunch.", "needs_reply": True},
        {"index": 2, "gist": "Grades are posted."},
        {"index": 99, "gist": "bogus index ignored"}]}})
    r = InboxService(srcs, llm).report()
    assert r.ok and r.data["count"] == 3 and r.data["per_account"] == {"personal": 1, "school": 2}
    assert "Bob asks about lunch." in r.message and "needs reply" in r.message
    assert "3. [school] TA — Lab moved" in r.message  # no gist -> still listed
    assert r.data["speak"].startswith("You have 3 unread emails.")


def test_broken_account_does_not_hide_others():
    r = InboxService([FakeSource("a", [], fail=True), FakeSource("b", [mm("b", 1, "X", "Hi")])], None).report()
    assert r.ok and "Couldn't read: a: RuntimeError" in r.message and r.data["count"] == 1


def test_no_accounts_gives_setup_hint():
    r = InboxService([], None, setup_hint="Run setup.").report()
    assert not r.ok and "Run setup." in r.message


def test_inbox_zero():
    r = InboxService([FakeSource("a", [])], None).report()
    assert r.ok and "no unread" in r.data["speak"].lower()


def test_router_routes_unread_summary(make_router):
    inbox = InboxService([FakeSource("a", [mm("a", 1, "Bob", "Lunch?")])], None)
    res = make_router(inbox=inbox).handle("summarize my unread emails")
    assert res.intent == "summarize_unread_email" and res.data["count"] == 1


def test_question_marks_need_reply_even_if_llm_unsure():
    r = InboxService([FakeSource("a", [mm("a", 1, "Priya", "Demo", "can we move it to 4pm?")])], None).report()
    assert "needs reply" in r.message
