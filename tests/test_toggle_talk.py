import threading
import time

import numpy as np

from korosuke.voice.audio import Recorder
from korosuke.voice.session import VoiceSession, key_handlers
from tests.test_voice import FakeRecorder, FakeSpeaker, FakeTranscriber


def session(make_router, text="open safari"):
    return VoiceSession(make_router(), FakeRecorder(), FakeTranscriber(text), FakeSpeaker(),
                        on_event=lambda e: None, sound=lambda n: None)


def wait_until(cond, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        time.sleep(0.01)
    return cond()


def test_tap_starts_tap_stops(make_router):
    s = session(make_router)
    on_press, on_release = key_handlers(s, "K", "toggle")
    on_press("K"); on_release("K")
    assert s.recording and s.recorder.started == 1
    on_press("K"); on_release("K")
    assert wait_until(lambda: s.transcriber.calls == 1) and not s.recording


def test_key_autorepeat_is_one_tap(make_router):
    s = session(make_router)
    on_press, on_release = key_handlers(s, "K", "toggle")
    for _ in range(5):
        on_press("K")  # held down: macOS repeats key-down events
    on_release("K")
    assert s.recording and s.recorder.started == 1


def test_other_keys_ignored(make_router):
    s = session(make_router)
    on_press, _ = key_handlers(s, "K", "toggle")
    on_press("X")
    assert not s.recording


def test_hold_mode_still_available(make_router):
    s = session(make_router)
    on_press, on_release = key_handlers(s, "K", "hold")
    on_press("K")
    assert s.recording
    on_release("K")
    assert wait_until(lambda: s.transcriber.calls == 1)


def test_double_stop_runs_once(make_router):
    s = session(make_router)
    s.press()
    ts = [threading.Thread(target=s.release) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert s.transcriber.calls == 1


def _chunk(level, n=1600):
    return np.full((n, 1), level, dtype=np.float32)


def test_silence_auto_stop_after_speech():
    now = {"t": 0.0}
    fired = threading.Event()
    r = Recorder(silence_s=1.5, on_auto_stop=fired.set, clock=lambda: now["t"])
    r._reset()
    r._callback(_chunk(0.0), 1600, None, None)  # quiet before speaking: no stop
    now["t"] = 2.0
    r._callback(_chunk(0.0), 1600, None, None)
    assert not fired.wait(0.1)
    r._callback(_chunk(0.2), 1600, None, None)  # speech
    now["t"] = 3.0
    r._callback(_chunk(0.0), 1600, None, None)  # 1.0 s quiet: keep going
    assert not fired.wait(0.1)
    now["t"] = 3.6
    r._callback(_chunk(0.0), 1600, None, None)  # 1.6 s quiet: stop
    assert fired.wait(1.0)


def test_auto_stop_fires_once_and_can_be_disabled():
    calls = []
    r = Recorder(silence_s=0, max_seconds=0.2, on_auto_stop=lambda: calls.append(1))
    r._reset()
    for _ in range(5):
        r._callback(_chunk(0.2), 1600, None, None)  # hits max length
    time.sleep(0.1)
    assert calls == [1]
