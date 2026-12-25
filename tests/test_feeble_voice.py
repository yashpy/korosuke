import numpy as np

from korosuke.voice.audio import Recorder, level_bar
from korosuke.voice.session import VoiceSession
from korosuke.voice.stt import audio_stats, boost
from tests.test_voice import FakeRecorder, FakeSpeaker


def test_boost_raises_quiet_audio_and_caps_gain():
    q = (np.sin(np.linspace(0, 100, 16000)) * 0.01).astype(np.float32)
    b, gain = boost(q)
    assert 0.35 < float(np.max(np.abs(b))) <= 0.9 + 1e-6 and gain == 40.0
    loud = (np.sin(np.linspace(0, 100, 16000)) * 0.5).astype(np.float32)
    _, g2 = boost(loud)
    assert round(g2, 2) == 1.8


def test_boost_leaves_silence_alone():
    b, gain = boost(np.zeros(1000, dtype=np.float32))
    assert gain == 1.0 and not b.any()


def test_adaptive_threshold_learns_room_noise():
    r = Recorder(speech_rms=0.004)
    r._reset()
    for _ in range(4):
        r._callback(np.full((1600, 1), 0.01, dtype=np.float32), 1600, None, None)  # noisy room
    assert round(r.threshold, 3) == 0.025
    quiet = Recorder(speech_rms=0.004)
    quiet._reset()
    for _ in range(4):
        quiet._callback(np.zeros((1600, 1), dtype=np.float32), 1600, None, None)
    assert quiet.threshold == 0.004  # floor keeps feeble voices detectable


def test_silent_microphone_is_reported(make_router):
    class SilentT:
        last_stats = {"peak": 0.0}
        def transcribe(self, a): return ""
    sp = FakeSpeaker()
    events = []
    s = VoiceSession(make_router(), FakeRecorder(), SilentT(), sp, on_event=events.append, sound=lambda n: None)
    s.press(); s.release()
    assert any("microphone is sending silence" in e.lower() for e in events)
    assert "microphone" in sp.said[-1]


def test_level_bar():
    assert level_bar(0) == "▯" * 10 and level_bar(0.1).count("▮") == 10
    assert audio_stats(np.zeros(0))["seconds"] == 0.0


def test_pick_input_prefers_builtin_mic():
    from korosuke.voice.audio import pick_input
    devs = [{"name": "Airdopes 148", "max_input_channels": 1}, {"name": "MacBook Pro Speakers", "max_input_channels": 0},
            {"name": "MacBook Pro Microphone", "max_input_channels": 1}]
    assert pick_input("auto", devs) == 2
    assert pick_input("airdopes", devs) == 0
    assert pick_input("default", devs) is None
    assert pick_input("auto", [{"name": "USB Mic", "max_input_channels": 1}]) is None  # no built-in -> system default
