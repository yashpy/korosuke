import numpy as np
import pytest

from korosuke.schemas import Result
from korosuke.tools.calc import parse_expression, safe_eval, words_to_numbers
from korosuke.voice.session import VoiceSession
from korosuke.voice.tts import Speaker, speech_text


class FakeRecorder:
    def __init__(self, seconds=1.0):
        self.samples = int(seconds * 16_000)
        self.started = 0

    def start(self):
        self.started += 1

    def stop(self):
        return np.zeros(self.samples, dtype=np.float32)


class FakeTranscriber:
    def __init__(self, text):
        self.text, self.calls = text, 0

    def transcribe(self, audio):
        self.calls += 1
        return self.text


class FakeSpeaker(Speaker):
    def __init__(self):
        super().__init__(enabled=False)
        self.said, self.stopped = [], 0

    def say(self, text):
        self.said.append(text)

    def stop(self):
        self.stopped += 1


def make_session(make_router, text, seconds=1.0):
    events = []
    s = VoiceSession(make_router(), FakeRecorder(seconds), FakeTranscriber(text), FakeSpeaker(),
                     on_event=events.append, sound=lambda _n: None)
    return s, events


def test_push_to_talk_full_cycle(make_router):
    s, events = make_session(make_router, "Hey Korosuke, open Safari.")
    assert s.press()
    res = s.release()
    assert res.ok and res.message == "[dry-run] open -a Safari"
    assert s.speaker.said == ["Opening Safari"]
    assert any("listening" in e for e in events)


def test_wake_word_optional_in_push_to_talk(make_router):
    s, _ = make_session(make_router, "what is 25 times for?")
    s.press()
    res = s.release()
    assert res.data["value"] == 100
    assert s.speaker.said == ["That's 100"]


def test_short_press_ignored(make_router):
    s, events = make_session(make_router, "open safari", seconds=0.1)
    s.press()
    assert s.release() is None
    assert s.transcriber.calls == 0
    assert "too short" in events[-1]


def test_key_repeat_does_not_restart_recording(make_router):
    s, _ = make_session(make_router, "open safari")
    assert s.press() and not s.press()
    assert s.recorder.started == 1


def test_release_without_press_is_noop(make_router):
    s, _ = make_session(make_router, "open safari")
    assert s.release() is None


def test_silence_apologises(make_router):
    s, _ = make_session(make_router, "")
    s.press()
    assert s.release() is None
    assert "didn't catch" in s.speaker.said[0]


def test_press_interrupts_speech(make_router):
    s, _ = make_session(make_router, "open safari")
    s.press()
    assert s.speaker.stopped == 1


@pytest.mark.parametrize("res,spoken", [
    (Result(ok=True, intent="calculate", message="2+2 = 4", data={"value_text": "4"}), "That's 4"),
    (Result(ok=True, intent="open_app", message="x", data={"target": {"kind": "url", "value": "https://mail.google.com"}}),
     "Opening mail.google.com"),
    (Result(ok=False, intent="reply_email", message="Understood: reply. That skill arrives in build step 5."),
     "Understood: reply. That skill arrives in build step 5."),
])
def test_speech_text(res, spoken):
    assert speech_text(res) == spoken


def test_speaker_command():
    assert Speaker("Samantha", 200).command("hi") == ["say", "-r", "200", "-v", "Samantha", "--", "hi"]


@pytest.mark.parametrize("text,expected", [
    ("twenty five times four", 100),
    ("what is 25 times for", 100),            # whisper homophone
    ("one hundred and five plus two", 107),
    ("three thousand two hundred divided by eight", 400),
    ("add 5 to 10", 15),                       # 'to' as a word, not 2
])
def test_spoken_numbers(text, expected):
    assert safe_eval(parse_expression(text)) == expected


def test_lone_number_is_not_a_calculation():
    assert parse_expression("what is 25") is None
    assert words_to_numbers("set a timer for ten minutes") == "set a timer for 10 minutes"
