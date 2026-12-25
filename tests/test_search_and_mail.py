import pytest

from korosuke.tools import files, web
from korosuke.tools.inbox import AppleMailSource, InboxService, apple_mail_script


@pytest.mark.parametrize("text,engine,query", [
    ("search for best laptops 2026", "google", "best laptops 2026"),
    ("search youtube for lofi music", "youtube", "lofi music"),
    ("ask claude how do black holes work", "claude", "how do black holes work"),
    ("ask chatgpt to write a poem", "chatgpt", "write a poem"),
    ("find cheap flights on google", "google", "cheap flights"),
    ("open youtube and search for python tutorials", "youtube", "python tutorials"),
    ("search on claude what is RAG", "claude", "what is RAG"),
    ("look up campus library hours", "google", "campus library hours"),
    ("search", "google", None),
])
def test_parse_search(text, engine, query):
    assert web.parse_search(text) == (engine, query)


def test_search_urls_are_encoded():
    assert web.search_url("claude", "what is RAG?") == "https://claude.ai/new?q=what%20is%20RAG%3F"
    assert web.search_url("youtube", "lo fi") == "https://www.youtube.com/results?search_query=lo%20fi"


@pytest.mark.parametrize("text,name,kind", [
    ("find my resume pdf", "resume", "pdf"), ("find files named budget", "budget", None),
    ("where is my project report", "project report", None), ("find photos from goa in finder", "goa", "public.image"),
])
def test_parse_find(text, name, kind):
    assert files.parse_find(text) == (name, kind)


def test_spotlight_query_and_filtering(tmp_path):
    seen = []
    a, b = tmp_path / "resume_old.pdf", tmp_path / "resume_new.pdf"
    a.write_text("x"); b.write_text("y")
    import os
    os.utime(a, (1, 1))
    def run(cmd, **kw):
        seen.append(cmd)
        class P: stdout = f"{a}\n{b}\n/Users/x/Library/junk.pdf\n"
        return P()
    out = files.spotlight("resume", "pdf", run=run, home=tmp_path)
    assert out == [str(b), str(a)]  # newest first, Library filtered
    assert 'kMDItemDisplayName == "*resume*"cd' in seen[0][3] and "com.adobe.pdf" in seen[0][3]


def test_router_web_and_files(make_router, monkeypatch):
    r = make_router()
    res = r.handle("ask claude how do black holes work")
    assert res.intent == "web_search" and res.data["url"].startswith("https://claude.ai/new?q=")
    monkeypatch.setattr("korosuke.tools.files.spotlight", lambda n, k: ["/Users/me/Docs/resume.pdf"])
    res = r.handle("find my resume pdf")
    assert res.intent == "find_files" and res.data["paths"] == ["/Users/me/Docs/resume.pdf"]


def test_apple_mail_source_parses_records():
    FS, RS = "\x1f", "\x1e"
    out = (f"Gmail{FS}Priya <p@x.com>{FS}Demo{FS}42{FS}Can we move it?\n tomorrow{RS}"
           f"School{FS}news@school.edu{FS}Digest{FS}43{FS}Top stories{RS}")
    msgs = AppleMailSource(runner=lambda s: (True, out)).unread(10)
    assert [(m.account, m.sender, m.subject) for m in msgs] == [("Gmail", "Priya", "Demo"), ("School", "news@school.edu", "Digest")]
    assert msgs[0].snippet == "Can we move it? tomorrow"
    r = InboxService([AppleMailSource(runner=lambda s: (True, out))]).report()
    assert r.data["per_account"] == {"Gmail": 1, "School": 1}


def test_apple_mail_errors_surface():
    r = InboxService([AppleMailSource(runner=lambda s: (False, "Mail.app has no accounts"))]).report()
    assert "no accounts" in r.message


def test_apple_mail_script_limits():
    assert "if n > 7 then set n to 7" in apple_mail_script(7)
