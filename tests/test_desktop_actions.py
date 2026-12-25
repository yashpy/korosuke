import json

import pytest

from korosuke.embeddings import HashingEmbedder
from korosuke.memory import MemoryStore
from korosuke.planner import Agent, split_steps
from korosuke.tools import clipboard as cb
from korosuke.tools.dock import dock_apps
from korosuke.tools.whatsapp import PhoneBook, chat_url, normalize_phone, parse_message
from tests.conftest import FakeLLM

DOCK = ["Finder", "WhatsApp", "Kiro", "Visual Studio Code", "Notes"]
APPS = {"whatsapp": "WhatsApp", "kiro": "Kiro", "visual studio code": "Visual Studio Code", "notes": "Notes",
        "finder": "Finder", "safari": "Safari", "textedit": "TextEdit"}


# ---------------------------------------------------------------- whatsapp parsing
@pytest.mark.parametrize("text,who,msg", [
    ('open whatsapp write mom "I will be late"', "mom", "I will be late"),
    ("whatsapp dad saying dinner is ready", "dad", "dinner is ready"),
    ("send mom a whatsapp message that I reached home", "mom", "I reached home"),
    ("message mom on whatsapp: call me", "mom", "call me"),
    ('write mom "hi" on whatsapp', "mom", "hi"),
    ("text my sister on whatsapp saying happy birthday", "my sister", "happy birthday"),
    ("write dad hello there", "dad", "hello there"),
    ("write my brother good night", "my brother", "good night"),
    ("message mom on whatsapp", "mom", None),
])
def test_parse_message(text, who, msg):
    assert parse_message(text) == (who, msg)


@pytest.mark.parametrize("raw,cc,out", [
    ("+1 480 555 0100", "", "14805550100"), ("0091 98765 43210", "", "919876543210"),
    ("(480) 555-0100", "1", "14805550100"), ("98765 43210", "91", "919876543210"), ("12", "", None),
])
def test_normalize_phone(raw, cc, out):
    assert normalize_phone(raw, cc) == out


def test_chat_url_encodes_but_never_sends():
    u = chat_url("14805550100", "on my way & hungry")
    assert u == "whatsapp://send?phone=14805550100&text=on%20my%20way%20%26%20hungry"


def test_phonebook_alias_then_contacts(tmp_path):
    seen = []
    def contacts(names):
        seen.append(names)
        return [("Aai Sharma", ["+91 98765 43210"])]
    pb = PhoneBook(tmp_path / "p.json", use_mac_contacts=True, contacts_fn=contacts,
                   aliases=lambda: {"mom": "Aai Sharma"})
    phones, display = pb.lookup("Mom")
    assert phones == ["919876543210"] and display == "Aai Sharma" and seen[0] == ["Aai Sharma"]


# ---------------------------------------------------------------- memory: phone + alias
def test_memory_saves_phone_and_alias(tmp_path):
    pb = PhoneBook(tmp_path / "p.json", use_mac_contacts=False)
    mem = MemoryStore(tmp_path / "m.json", tmp_path / "c.json", HashingEmbedder(), phonebook=pb)
    assert mem.remember("remember mom's number is +1 480 555 0100").kind == "phone"
    assert json.loads((tmp_path / "p.json").read_text()) == {"mom": "14805550100"}
    assert mem.remember("remember dad means Papa Sharma").kind == "alias"
    mem.remember("remember dad means Baba")  # replaces old alias
    assert mem.aliases() == {"dad": "Baba"}
    with pytest.raises(ValueError):
        mem.remember("remember mom's number is 12 345 6")  # 6 digits -> not a number
    assert mem.forget("forget mom's number") is not None and pb.local() == {}


# ---------------------------------------------------------------- dock
def test_dock_apps_reads_plist(tmp_path):
    import plistlib
    p = tmp_path / "dock.plist"
    p.write_bytes(plistlib.dumps({"persistent-apps": [
        {"tile-data": {"file-label": "WhatsApp", "file-data": {"_CFURLString": "file:///Applications/WhatsApp.app/"}}},
        {"tile-data": {"file-data": {"_CFURLString": "file:///Applications/Kiro.app/"}}}]}))
    assert dock_apps(p) == ["Finder", "WhatsApp", "Kiro"]
    assert dock_apps(tmp_path / "missing.plist") == ["Finder"]


# ---------------------------------------------------------------- clipboard
@pytest.mark.parametrize("cmd,content,ext", [
    ("write this python code", "x = 1", ".py"), ("write this", "def f():\n  pass", ".py"),
    ("write it", "const a = 1;", ".js"), ("paste the javascript", "x", ".js"), ("write it", "hello", ".txt"),
    ("write this c++ code", "int x;", ".cpp"),
])
def test_guess_ext(cmd, content, ext):
    assert cb.guess_ext(cmd, content) == ext


def test_write_snippet(tmp_path):
    p = cb.write_snippet("print(1)", ".py", tmp_path)
    assert p.suffix == ".py" and p.read_text() == "print(1)\n"


def test_paste_script_targets_app():
    s = cb.paste_script("Notes")
    assert 'tell application "Notes" to activate' in s and 'keystroke "v" using command down' in s


# ---------------------------------------------------------------- router flows
@pytest.fixture
def desk(make_router, tmp_path, monkeypatch):
    pb = PhoneBook(tmp_path / "p.json", use_mac_contacts=False)
    mem = MemoryStore(tmp_path / "m.json", tmp_path / "c.json", HashingEmbedder(), phonebook=pb)
    pb.aliases = mem.aliases
    r = make_router(FakeLLM(), memory=mem, whatsapp=pb, dock=lambda: DOCK, snippets_dir=tmp_path / "snips")
    r._apps = dict(APPS)
    monkeypatch.setattr("korosuke.tools.clipboard.read_clipboard", lambda: "def hello():\n    print('hi')\n")
    return r, pb, tmp_path


def test_plain_open_app_wins_over_examples(desk):
    r, _, _ = desk
    for t in ("open whatsapp", "open vs code", "open kiro", "open finder"):
        assert r.classify(t).intent == "open_app", t


def test_whatsapp_unknown_then_learned(desk, monkeypatch):
    r, pb, _ = desk
    res = r.handle('open whatsapp write mom "on my way"')
    assert res.ok and res.data["by_search"]  # unknown number -> WhatsApp's own search, still needs "send"
    r.handle("cancel")
    r.handle("remember mom's number is +1 480 555 0100")
    sent, opened = [], []
    monkeypatch.setattr("korosuke.tools.whatsapp.open_chat", lambda p, t: (opened.append((p, t)), (True, ""))[1])
    monkeypatch.setattr("korosuke.tools.whatsapp.press_send", lambda: (sent.append(1), (True, ""))[1])
    r.dry_run = False
    res = r.handle('open whatsapp write mom "on my way"')
    assert res.data["awaiting_confirmation"] and opened == [("14805550100", "on my way")] and sent == []
    assert r.handle("send").ok and sent == [1]


def test_whatsapp_cancel_never_presses_return(desk, monkeypatch):
    r, pb, _ = desk
    pb.save("dad", "+14805550111")
    sent = []
    monkeypatch.setattr("korosuke.tools.whatsapp.open_chat", lambda p, t: (True, ""))
    monkeypatch.setattr("korosuke.tools.whatsapp.press_send", lambda: (sent.append(1), (True, ""))[1])
    r.dry_run = False
    r.handle("whatsapp dad saying dinner is ready")
    assert "not sent" in r.handle("cancel").message and sent == []


def test_open_whatsapp_and_write_is_two_steps(desk):
    r, pb, tmp = desk
    pb.save("mom", "+14805550100")
    res = Agent(r).handle('open whatsapp and write mom "hi"')
    assert "open -a WhatsApp" in res.message and "WhatsApp → mom" in res.message


def test_clipboard_code_opens_in_last_editor(desk, monkeypatch):
    r, _, tmp = desk
    opened = []
    monkeypatch.setattr("korosuke.tools.clipboard.open_file_with", lambda app, p: (opened.append((app, p)), (True, ""))[1])
    r.dry_run = False
    monkeypatch.setattr("korosuke.tools.apps.open_verified", lambda t, dry_run=False: (True, f"Opened {t.value}"))
    Agent(r).handle("open vs code and write this python code which is present in clipboard")
    app, path = opened[0]
    assert app == "Visual Studio Code" and path.suffix == ".py" and "def hello" in path.read_text()


def test_clipboard_editor_alias_and_paste_into_notes(desk, monkeypatch):
    r, _, _ = desk
    r.handle("remember editor means Kiro")
    assert "in Kiro" in r.handle("write the code I copied").message
    pasted = []
    monkeypatch.setattr("korosuke.tools.clipboard.paste_into", lambda app: (pasted.append(app), (True, "ok"))[1])
    r.dry_run = False
    r.handle("paste the clipboard into notes")
    assert pasted == ["Notes"]


def test_dock_apps_need_confirmation(desk, monkeypatch):
    r, _, _ = desk
    opened = []
    monkeypatch.setattr("korosuke.tools.apps.open_target", lambda t, dry_run=False: (opened.append(t.value), (True, ""))[1])
    r.dry_run = False
    res = r.handle("open all apps present in the lower bar")
    assert res.data["apps"] == DOCK and opened == []
    assert r.handle("yes").ok and opened == DOCK


def test_quoted_message_never_split():
    assert split_steps('whatsapp mom "eat and then sleep"') == ['whatsapp mom "eat and then sleep"']
