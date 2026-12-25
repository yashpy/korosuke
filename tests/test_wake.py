import pytest

from korosuke.wake import detect_wake


@pytest.mark.parametrize("heard,command", [
    ("hey korosuke open safari", "open safari"),
    ("Korosuke, what is 2 plus 2", "what is 2 plus 2"),
    # real faster-whisper mishearings of "Korosuke" (no name hint)
    ("Hey, Corsook, open Safari.", "open Safari"),
    ("Courseuke, what is 5 plus 5?", "what is 5 plus 5"),
    ("Okay, Corsu can reply to this email.", "reply to this email"),
    ("High-core Suq, open notes.", "open notes"),
    ("hey koro suke open mail", "open mail"),   # STT split the name
])
def test_wakes_on_variants(heard, command):
    r = detect_wake(heard, "Korosuke")
    assert r.woke and r.command == command


@pytest.mark.parametrize("heard", [
    "open safari", "hey cursor open file", "course I want to reply", "corporate email please",
    "close the window", "hey nova open safari", "", "hey",
])
def test_ignores_non_wake(heard):
    assert not detect_wake(heard, "Korosuke").woke


def test_custom_name_and_alias():
    assert detect_wake("hey jarvis open notes", "Jarvis").command == "open notes"
    assert detect_wake("hey kiteretsu open notes", "Korosuke", aliases=["Kiteretsu"]).woke


def test_whisper_misheard_name_phrase():
    r = detect_wake("Of course you can. Open WhatsApp and write mom on my way.", "Korosuke")
    assert r.woke and r.command == "Open WhatsApp and write mom on my way"
    assert not detect_wake("of course I will do it", "Korosuke").woke
