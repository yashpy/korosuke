import time

import numpy as np
import pytest

from korosuke.tools.whatsapp import PhoneBook, name_candidates, search_chat_script
from korosuke.voice.continuous import ContinuousListener, Segmenter
from tests.conftest import FakeLLM


# ---------------------------------------------------------------- family names
def test_relation_words_expand():
    assert {"mom", "mummy", "aai", "maa"} <= set(name_candidates("mother"))
    assert {"dad", "papa", "baba"} <= set(name_candidates("Baba"))
    assert {"sister", "didi", "tai"} <= set(name_candidates("didi"))
    assert name_candidates("Priya") == ["priya"]


def contacts(db):
    return lambda names: [(n, p) for n, p in db if any(n.lower().startswith(x) for x in names)]


def test_mother_finds_mummy_exactly(tmp_path):
    db = [("Mummy", ["+91 90000 00001"]), ("Mark Lee", ["+1 480 555 0100"]), ("Mahesh", ["+91 90000 00002"])]
    pb = PhoneBook(tmp_path / "p.json", contacts_fn=contacts(db))
    people, _ = pb.people("mother")
    assert people == [("Mummy", "919000000001")]  # "ma" prefix must not pick Mark/Mahesh


def test_baba_and_didi(tmp_path):
    db = [("Baba", ["+91 90000 00003"]), ("Didi Pune", ["+91 90000 00004"])]
    pb = PhoneBook(tmp_path / "p.json", contacts_fn=contacts(db))
    assert pb.people("baba")[0] == [("Baba", "919000000003")]
    assert pb.people("didi")[0] == [("Didi Pune", "919000000004")]  # first word matches


def test_two_mothers_means_ask(tmp_path, make_router):
    db = [("Mom", ["+1 111 111 1111"]), ("Aai", ["+91 90000 00005"])]
    pb = PhoneBook(tmp_path / "p.json", contacts_fn=contacts(db))
    r = make_router(FakeLLM(), whatsapp=pb)
    res = r.handle("send message to mother saying I reached")
    assert not res.ok and "Several contacts match mother" in res.message and r.pending is None


def test_send_message_to_mother_end_to_end(tmp_path, make_router, monkeypatch):
    pb = PhoneBook(tmp_path / "p.json", contacts_fn=contacts([("Mummy", ["+91 90000 00001"])]))
    r = make_router(FakeLLM(), whatsapp=pb)
    opened, sent = [], []
    monkeypatch.setattr("korosuke.tools.whatsapp.open_chat", lambda p, t: (opened.append((p, t)), (True, ""))[1])
    monkeypatch.setattr("korosuke.tools.whatsapp.press_send", lambda: (sent.append(1), (True, ""))[1])
    r.dry_run = False
    res = r.handle("send message to mother saying I reached home")
    assert res.intent == "whatsapp_message" and opened == [("919000000001", "I reached home")] and not sent
    assert r.handle("send").ok and sent == [1]


def test_unknown_name_uses_whatsapp_search(tmp_path, make_router, monkeypatch):
    pb = PhoneBook(tmp_path / "p.json", contacts_fn=lambda names: [])
    r = make_router(FakeLLM(), whatsapp=pb)
    searched = []
    monkeypatch.setattr("korosuke.tools.whatsapp.open_chat_by_name", lambda n, t: (searched.append((n, t)), (True, ""))[1])
    r.dry_run = False
    res = r.handle("tell didi I am coming")
    assert searched == [("didi", "I am coming")] and "check the chat name" in res.message
    assert "Please check" in res.data["speak"]


def test_search_script_never_presses_send():
    s = search_chat_script('Di"di')
    assert 'keystroke "Di\\"di"' in s and s.count("key code 36") == 1  # Return only opens the chat


def test_tell_me_is_not_whatsapp(make_router):
    r = make_router()
    assert r.classify("tell me my meetings today").intent != "whatsapp_message"


# ---------------------------------------------------------------- continuous listening
def blk(level):
    return np.full(1600, level, dtype=np.float32)


def test_segmenter_cuts_one_utterance():
    seg = Segmenter(silence_s=0.5, min_speech_s=0.3)
    out = [seg.feed(blk(0.0)) for _ in range(10)]
    out += [seg.feed(blk(0.2)) for _ in range(6)]
    out += [seg.feed(blk(0.0)) for _ in range(5)]
    utts = [u for u in out if u is not None]
    assert len(utts) == 1 and utts[0].size >= 6 * 1600


def test_segmenter_ignores_clicks():
    seg = Segmenter(silence_s=0.3, min_speech_s=0.4)
    out = [seg.feed(blk(0.2))] + [seg.feed(blk(0.0)) for _ in range(5)]
    assert all(u is None for u in out)


class FakeAgent:
    def __init__(self):
        self.cmds, self.waiting, self.expects = [], False, None

    def handle(self, text):
        from korosuke.schemas import Result
        self.cmds.append(text)
        return Result(ok=True, message="ok")


class Speaker:
    def __init__(self): self.said, self._proc = [], None
    def say(self, t): self.said.append(t)


class T:
    def __init__(self, texts): self.texts = list(texts)
    def transcribe(self, a): return self.texts.pop(0)


def listener(texts, now):
    agent = FakeAgent()
    return ContinuousListener(agent, T(texts), Speaker(), "Korosuke", clock=lambda: now["t"], on_event=lambda e: None), agent


def test_wake_word_with_command():
    now = {"t": 0.0}
    L, agent = listener(["Korosuke, open notes"], now)
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["open notes"]


def test_no_wake_word_is_ignored():
    now = {"t": 0.0}
    L, agent = listener(["I was talking to my friend about notes"], now)
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == []


def test_wake_word_alone_then_follow_up():
    now = {"t": 0.0}
    L, agent = listener(["Korosuke.", "open safari", "and what about notes"], now)
    L.handle_utterance(np.zeros(10))
    assert L.speaker.said == ["Yes?"] and agent.cmds == []
    now["t"] = 3.0
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["open safari"]
    now["t"] = 30.0  # follow-up window over
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["open safari"]


def test_answer_to_question_needs_no_wake_word():
    now = {"t": 100.0}
    L, agent = listener(["send"], now)
    agent.waiting, agent.expects = True, "confirm"  # e.g. "Should I send it?"
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["send"]


def test_muted_while_korosuke_speaks_and_when_paused():
    now = {"t": 0.0}
    L, agent = listener([], now)
    class Talking:
        def poll(self): return None
    L.speaker._proc = Talking()
    for _ in range(20):
        L.feed(blk(0.3))
    assert agent.cmds == [] and L.seg.cur == []
    L.speaker._proc = None
    now["t"] = 5.0
    L.pause()
    for _ in range(20):
        L.feed(blk(0.3))
    assert L.seg.cur == []


def test_arm_button_skips_name():
    now = {"t": 0.0}
    L, agent = listener(["open whatsapp"], now)
    L.arm()
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["open whatsapp"]


def test_after_command_name_is_required_again():
    now = {"t": 0.0}
    L, agent = listener(["Korosuke open notes", "I was talking about the weather"], now)
    L.handle_utterance(np.zeros(10))
    now["t"] = 2.0
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["open notes"]


def test_tv_audio_cannot_answer_a_yes_no_question():
    now = {"t": 100.0}
    L, agent = listener(["What's up, Mom? Seeing our billet.", "yes send it"], now)
    agent.waiting, agent.expects = True, "confirm"
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == []  # random speech ignored while waiting for yes/no
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["yes send it"]


def test_free_text_answer_within_follow_up():
    now = {"t": 0.0}
    L, agent = listener(["how is everything?"], now)
    agent.waiting, agent.expects = True, "text"  # "What should I tell Baba?"
    L.armed_until = 5.0
    now["t"] = 2.0
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["how is everything?"]


def test_what_should_i_tell_baba_flow(tmp_path, make_router, monkeypatch):
    pb = PhoneBook(tmp_path / "p.json", contacts_fn=contacts([("Baba", ["+91 90000 00003"])]))
    r = make_router(FakeLLM(), whatsapp=pb)
    opened = []
    monkeypatch.setattr("korosuke.tools.whatsapp.open_chat", lambda p, t: (opened.append((p, t)), (True, ""))[1])
    r.dry_run = False
    q = r.handle("Send message to Baba.")
    assert q.message == "What should I tell Baba?" and r.expects == "text" and not opened
    res = r.handle("ask how is everything")
    assert opened == [("919000000003", "ask how is everything")] and r.expects == "confirm"
    assert res.intent == "whatsapp_message"


def test_whats_up_is_whatsapp_when_messaging(tmp_path, make_router, monkeypatch):
    pb = PhoneBook(tmp_path / "p.json", contacts_fn=contacts([("Mummy", ["+91 90000 00001"])]))
    r = make_router(FakeLLM(), whatsapp=pb)
    opened = []
    monkeypatch.setattr("korosuke.tools.whatsapp.open_chat", lambda p, t: (opened.append((p, t)), (True, ""))[1])
    r.dry_run = False
    r.handle("What's up Mom, saying I'll be late.")
    assert opened == [("919000000001", "I'll be late.")]


@pytest.mark.parametrize("text,who,msg", [
    ("Send message to Baba.", "Baba", None),
    ("WhatsApp, Baba asking, how is everything?", "Baba", "how is everything?"),
    ("open whatsapp, send message to baba ask how is everything?", "baba", "how is everything?"),
])
def test_parse_real_transcripts(text, who, msg):
    from korosuke.tools.whatsapp import parse_message
    assert parse_message(text) == (who, msg)


class FakeKeys:
    RETURN, V, F, A, CMD = 36, 9, 3, 0, 1 << 20
    NeedsAccessibility = PermissionError
    def __init__(self, ok=True): self.ok, self.log = ok, []
    def require(self):
        if not self.ok:
            raise PermissionError("turn ON Korosuke in Accessibility")
    def activate(self, app, wait=0.8): self.log.append(("activate", app))
    def press(self, code, flags=0): self.log.append(("press", code, flags))
    def type_text(self, t): self.log.append(("type", t))


def test_search_fallback_key_sequence_never_sends():
    from korosuke.tools.whatsapp import open_chat_by_name
    k = FakeKeys()
    ok, _ = open_chat_by_name("Baba", "how is everything?", keys=k)
    assert ok and k.log[0] == ("activate", "WhatsApp")
    assert ("type", "Baba") in k.log and k.log[-1] == ("type", "how is everything?")
    assert [x for x in k.log if x == ("press", 36, 0)] == [("press", 36, 0)]  # one Return: opens chat only


def test_missing_accessibility_explains():
    from korosuke.tools.whatsapp import press_send
    ok, msg = press_send(keys=FakeKeys(ok=False))
    assert not ok and "Accessibility" in msg


@pytest.mark.parametrize("text,ok", [
    ("send message to Baba saying testing Korosuke", True), ("Open WhatsApp.", True), ("tell baba I am fine", True),
    ("search for best laptops", True), ("Go! Go! Go! Go! Go! Go!", False), ("Okay. Okay. Okay. Alright.", False),
    ("What's up, Mom? Seeing our billet.", False), ("I was just talking about the weather", False),
])
def test_looks_like_command(text, ok):
    from korosuke.voice.continuous import looks_like_command
    assert looks_like_command(text) is ok


def test_command_without_wake_word_runs_but_chatter_does_not():
    now = {"t": 0.0}
    L, agent = listener(["open whatsapp", "There you go. There you go. There you go.", "I was talking about it"], now)
    for _ in range(3):
        L.handle_utterance(np.zeros(10))
    assert agent.cmds == ["open whatsapp"]


def test_wake_word_can_be_required():
    now = {"t": 0.0}
    L, agent = listener(["open whatsapp"], now)
    L.require_wake_word = True
    L.handle_utterance(np.zeros(10))
    assert agent.cmds == []


def test_pause_really_closes_the_microphone(monkeypatch):
    now = {"t": 0.0}
    L, agent = listener([], now)
    opened, closed = [], []
    class Stream:
        def stop(self): closed.append(1)
        def close(self): pass
    monkeypatch.setattr(L, "_open_stream", lambda: (opened.append(1), setattr(L, "_stream", Stream())))
    L._stream = Stream()
    L.pause()
    assert not L.mic_open and closed == [1] and L.paused
    L.resume()
    assert opened == [1] and L.mic_open and not L.paused


def test_pause_by_voice(monkeypatch):
    now = {"t": 0.0}
    L, agent = listener(["pause listening"], now)
    monkeypatch.setattr(L, "_close_stream", lambda: None)
    L.handle_utterance(np.zeros(10))
    assert L.paused and agent.cmds == [] and "microphone is off" in L.speaker.said[-1]
