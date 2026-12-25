"""Heavy WhatsApp coverage: many phrasings → right person + right message; auto-send timing and safety."""
import time

import pytest

from korosuke.tools.whatsapp import PhoneBook, press_send
from tests.conftest import FakeLLM

MOTHER, BABA = "919000000006", "919000000007"


@pytest.fixture
def wa(tmp_path, make_router, monkeypatch):
    pb = PhoneBook(tmp_path / "p.json", use_mac_contacts=False)
    pb.save("mother", "+91 90000 00006")
    pb.save("baba", "+91 90000 00007")
    r = make_router(FakeLLM(), whatsapp=pb)
    r.dry_run = False
    opened, sent, notes = [], [], []
    monkeypatch.setattr("korosuke.tools.whatsapp.open_chat", lambda p, t: (opened.append((p, t)), (True, ""))[1])
    monkeypatch.setattr("korosuke.tools.whatsapp.press_send", lambda: (sent.append(1), (True, ""))[1])
    r.notify = notes.append
    r._apps = {**r.apps, "whatsapp": "WhatsApp"}
    monkeypatch.setattr("korosuke.tools.apps.open_verified", lambda t, dry_run=False: (True, f"Opened {t.value}"))
    return r, opened, sent, notes


PHRASES = [
    ("send message to mother saying I am coming home", MOTHER, "I am coming home"),
    ("Send a message to mom saying I'll be late.", MOTHER, "I'll be late."),
    ("message aai that dinner was great", MOTHER, "dinner was great"),
    ("tell mummy I reached safely", MOTHER, "I reached safely"),
    ("WhatsApp mother: call me when free", MOTHER, "call me when free"),
    ("What's up Mom, saying I'll be late.", MOTHER, "I'll be late."),           # Whisper: WhatsApp -> What's up
    ("open whatsapp and send message to baba asking how is everything?", BABA, "how is everything?"),
    ("open whatsapp, send message to baba ask how is everything?", BABA, "how is everything?"),
    ("WhatsApp, Baba asking, how is everything?", BABA, "how is everything?"),
    ("send message to dad saying happy birthday", BABA, "happy birthday"),
    ("text papa that I will call tonight", BABA, "I will call tonight"),
    ("message father saying the exam went well", BABA, "the exam went well"),
    ('open whatsapp write baba "good night"', BABA, "good night"),
    ("tell baba I am fine", BABA, "I am fine"),
]


@pytest.mark.parametrize("text,phone,msg", PHRASES)
def test_phrasings_open_right_chat(wa, text, phone, msg):
    from korosuke.planner import Agent
    r, opened, sent, _ = wa
    r.auto_send = False
    Agent(r).handle(text)
    assert opened and opened[-1] == (phone, msg), opened
    assert sent == []  # nothing sent without auto-send/confirmation


def test_auto_send_fires_after_delay(wa):
    r, opened, sent, notes = wa
    r.auto_send, r.auto_send_delay = True, 0.3
    res = r.handle("send message to baba asking how is everything?")
    assert res.data["auto_send"] and "say 'cancel'" in res.message and sent == []
    time.sleep(0.6)
    assert sent == [1] and notes and notes[0].ok and "Sent to baba" in notes[0].message
    assert r.pending is None


def test_cancel_within_window_stops_send(wa):
    r, opened, sent, notes = wa
    r.auto_send, r.auto_send_delay = True, 0.4
    r.handle("send message to mother saying test")
    assert r.handle("cancel").ok
    time.sleep(0.7)
    assert sent == [] and notes == []


def test_send_now_skips_wait_and_timer_does_not_double_send(wa):
    r, opened, sent, notes = wa
    r.auto_send, r.auto_send_delay = True, 0.3
    r.handle("send message to mother saying test")
    assert r.handle("send").ok
    time.sleep(0.6)
    assert sent == [1] and notes == []


def test_late_cancel_says_already_sent(wa):
    r, opened, sent, notes = wa
    r.auto_send, r.auto_send_delay = True, 0.1
    r.handle("send message to mother saying test")
    time.sleep(0.4)
    assert sent == [1]
    assert r.handle("cancel").message == "There's nothing waiting for a yes or no right now."


def test_search_fallback_never_auto_sends(wa, monkeypatch):
    r, opened, sent, notes = wa
    r.auto_send, r.auto_send_delay = True, 0.1
    monkeypatch.setattr("korosuke.tools.whatsapp.open_chat_by_name", lambda n, t: (True, ""))
    res = r.handle("send message to Riya saying hi")  # unknown: found only by WhatsApp search
    time.sleep(0.4)
    assert res.data["by_search"] and sent == [] and r.pending is not None


def test_ask_then_answer_then_auto_send(wa):
    r, opened, sent, notes = wa
    r.auto_send, r.auto_send_delay = True, 0.2
    assert r.handle("Send message to Baba.").message == "What should I tell Baba?"
    r.handle("ask how is everything")
    time.sleep(0.5)
    assert opened == [(BABA, "ask how is everything")] and sent == [1]


# ---------------------------------------------------------------- press_send safety
class Keys:
    RETURN, V, F, A, CMD = 36, 9, 3, 0, 1 << 20
    NeedsAccessibility = PermissionError
    def __init__(self, ok=True): self.ok, self.log = ok, []
    def require(self):
        if not self.ok:
            raise PermissionError("Accessibility → turn ON Korosuke")
    def activate(self, app, wait=0.8): self.log.append("activate")
    def press(self, code, flags=0): self.log.append(("press", code))


def test_press_send_only_when_whatsapp_in_front():
    k = Keys()
    ok, _ = press_send(keys=k, front=lambda: "net.whatsapp.WhatsApp", settle=0, sleep=lambda s: None)
    assert ok and k.log[-1] == ("press", 36)


def test_press_send_refuses_if_other_app_in_front():
    k = Keys()
    ok, msg = press_send(keys=k, front=lambda: "com.google.Chrome", settle=0, sleep=lambda s: None)
    assert not ok and ("press", 36) not in k.log and "didn't press" in msg


def test_press_send_needs_accessibility():
    ok, msg = press_send(keys=Keys(ok=False), front=lambda: "net.whatsapp.WhatsApp", settle=0, sleep=lambda s: None)
    assert not ok and "Accessibility" in msg


def test_keys_go_through_launcher_fifo(tmp_path, monkeypatch):
    import os
    from korosuke.tools import keys
    fifo = tmp_path / "keys.fifo"
    os.mkfifo(fifo)
    rd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    monkeypatch.setenv("KOROSUKE_KEYS_FIFO", str(fifo))
    (tmp_path / "ax_status").write_text("1")
    assert keys.trusted()
    keys.press(36)
    keys.press(9, keys.CMD)
    assert os.read(rd, 1024).decode() == "press 36 0\npress 9 1048576\n"
    (tmp_path / "ax_status").write_text("0")
    assert not keys.trusted()
    os.close(rd)


@pytest.mark.parametrize("text,who,msg", [
    ("Send message to Baba. Bring WhatsApp.", "Baba", None),          # sentence ended: ask what to say
    ("open WhatsApp and ask Baba what's going on", "Baba", "what's going on"),
    ("ask mother how is she", "mother", "how is she"),
])
def test_parse_more_real_transcripts(text, who, msg):
    from korosuke.tools.whatsapp import parse_message
    assert parse_message(text) == (who, msg)


def test_send_retries_after_failed_send(wa, monkeypatch):
    r, opened, sent, notes = wa
    r.auto_send = False
    calls = iter([(False, "Accessibility off"), (True, "")])
    monkeypatch.setattr("korosuke.tools.whatsapp.press_send", lambda: next(calls))
    r.handle("send message to baba saying hi")
    assert not r.handle("send").ok          # first press blocked
    res = r.handle("Send by itself.")       # retry
    assert res.ok and "Sent to baba" in res.message and r.last_unsent is None


def test_send_by_itself_without_context_is_not_a_chat_named_by(wa):
    r, opened, sent, notes = wa
    res = r.handle("Send by itself.")
    assert opened == [] and "by" not in res.message.split("’s chat")[0]
