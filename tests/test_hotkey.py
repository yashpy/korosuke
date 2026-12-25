import pytest

from korosuke.voice.hotkey import KeyRouter, keycode

OPT = 1 << 19


def router():
    ev = []
    return KeyRouter(61, lambda t: ev.append("press"), lambda t: ev.append("release")), ev


def test_right_option_press_release():
    r, ev = router()
    r.flags_changed(61, OPT)
    r.flags_changed(61, OPT)  # duplicate flag event: no second press
    r.flags_changed(61, 0)
    assert ev == ["press", "release"]


def test_other_modifier_ignored():
    r, ev = router()
    r.flags_changed(58, OPT)  # LEFT option
    r.flags_changed(55, 1 << 20)
    assert ev == []


def test_function_key_down_up_ignores_repeat():
    ev = []
    r = KeyRouter(keycode("f5"), lambda t: ev.append("p"), lambda t: ev.append("r"))
    r.key_down(96, False); r.key_down(96, True); r.key_up(96)
    r.key_down(97, False)
    assert ev == ["p", "r"]


def test_unknown_key_name():
    with pytest.raises(ValueError):
        keycode("hyperkey")


def test_router_drives_toggle_session(make_router):
    import time
    from korosuke.voice.session import VoiceSession, key_handlers
    from tests.test_voice import FakeRecorder, FakeSpeaker, FakeTranscriber
    s = VoiceSession(make_router(), FakeRecorder(), FakeTranscriber("open safari"), FakeSpeaker(),
                     on_event=lambda e: None, sound=lambda n: None)
    p, rl = key_handlers(s, "KEY", "toggle")
    r = KeyRouter(61, p, rl, token="KEY")
    r.flags_changed(61, OPT); r.flags_changed(61, 0)
    assert s.recording
    r.flags_changed(61, OPT); r.flags_changed(61, 0)
    for _ in range(100):
        if s.transcriber.calls: break
        time.sleep(0.01)
    assert s.transcriber.calls == 1
