"""Real round trip: macOS `say` -> audio file -> faster-whisper -> router. Skipped if unavailable."""
import shutil
import subprocess

import pytest

pytest.importorskip("faster_whisper")
pytestmark = pytest.mark.skipif(not shutil.which("say"), reason="needs macOS say")

from korosuke.voice.session import VoiceSession  # noqa: E402
from korosuke.voice.stt import Transcriber  # noqa: E402
from korosuke.voice.tts import Speaker  # noqa: E402


@pytest.fixture(scope="module")
def transcriber():
    return Transcriber("base.en", "Korosuke")


@pytest.mark.parametrize("spoken,intent", [
    ("Hey Korosuke, what is 25 times 4", "calculate"),
    ("Okay Korosuke, reply to this email", "reply_email"),
    ("Korosuke, open Safari", "open_app"),
    ("I want to reply to this email", "reply_email"),
    ("Give me a summary of my unread emails", "summarize_unread_email"),
])
def test_spoken_round_trip(tmp_path, transcriber, make_router, spoken, intent):
    f = tmp_path / "cmd.aiff"
    subprocess.run(["say", "-o", str(f), spoken], check=True)
    s = VoiceSession(make_router(), None, transcriber, Speaker(enabled=False),
                     on_event=lambda _e: None, sound=lambda _n: None)
    res = s.process(f)
    assert res is not None and res.intent == intent
