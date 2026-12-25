from korosuke.ui.state import UiState, short
from tests.test_voice import FakeRecorder, FakeSpeaker, FakeTranscriber
from korosuke.voice.session import VoiceSession


def test_state_transitions_and_history():
    s = UiState()
    s.update("listening")
    assert s.snapshot()["icon"] == "🎙"
    s.update("heard", "open safari")
    assert s.snapshot()["status"] == "thinking" and s.snapshot()["heard"] == "open safari"
    s.update("result", "✓ Opened Safari\nmore")
    snap = s.snapshot()
    assert snap["status"] == "idle" and snap["history"] == ["✓ Opened Safari"]
    s.update("result", "· Couldn't find app")
    assert s.snapshot()["status"] == "error"
    s.update("result", "✓ Draft ready", waiting=True)
    assert s.snapshot()["icon"] == "❓"


def test_version_bumps_only_on_change():
    s = UiState()
    v = s.snapshot()["version"]
    s.update("idle")
    assert s.snapshot()["version"] == v + 1


def test_short():
    assert short("a" * 100, 10) == "a" * 9 + "…" and short("x\ny") == "x" and short("") == ""


def test_session_reports_states(make_router):
    seen = []
    sess = VoiceSession(make_router(), FakeRecorder(), FakeTranscriber("open safari"), FakeSpeaker(),
                        on_event=lambda e: None, sound=lambda n: None, on_state=lambda s, d: seen.append(s))
    sess.press()
    sess.release()
    assert seen == ["listening", "thinking", "heard", "result"]


def test_menubar_builds_without_running(make_router):
    import pytest
    rumps = pytest.importorskip("rumps")
    from korosuke.config import Settings
    from korosuke.planner import Agent
    from korosuke.ui.menubar import MenuBarApp
    sess = VoiceSession(make_router(), FakeRecorder(), FakeTranscriber(""), FakeSpeaker(), on_event=lambda e: None)
    state = UiState()
    app = MenuBarApp(Agent(make_router()), sess, Settings(), "alt_r", state)
    state.update("listening")
    app.redraw()
    assert app.title == "🎙" and app.status_item.title.startswith("Listening")
    app.timer.stop()


def test_main_window_controls():
    import pytest
    AppKit = pytest.importorskip("AppKit")
    AppKit.NSApplication.sharedApplication()
    from korosuke.ui.window import MainWindow
    seen = []
    w = MainWindow("hint", lambda: seen.append("toggle"), seen.append, lambda: None, lambda: None)
    w.update({"status": "listening", "heard": "open notes", "result": "✓ Opened Notes"})
    assert w.listen.title() == "■  Stop listening" and w.heard.stringValue() == "open notes"
    w.listen.performClick_(None)
    w.field.setStringValue_("open safari")
    w.field.performClick_(None)
    assert seen == ["toggle", "open safari"] and w.field.stringValue() == ""
    w.update({"status": "idle"})
    assert w.listen.title() == "▶︎  Start listening"
