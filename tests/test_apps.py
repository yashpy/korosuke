import pytest

from korosuke.tools.apps import Target, extract_app_name, open_target, resolve
from tests.conftest import FAKE_APPS


@pytest.mark.parametrize("text,name", [
    ("open safari", "safari"),
    ("could you launch outlook for me", "outlook"),
    ("bring up the calculator app", "calculator"),
    ("go to gmail", "gmail"),
    ("please fire up spotify now", "spotify"),
    ("what is 2 plus 2", None),
])
def test_extract_app_name(text, name):
    assert extract_app_name(text) == name


@pytest.mark.parametrize("name,target", [
    ("safari", Target("app", "Safari")),
    ("outlook", Target("app", "Microsoft Outlook")),
    ("chrome", Target("app", "Google Chrome")),
    ("gmail", Target("url", "https://mail.google.com")),
    ("safar", Target("app", "Safari")),           # typo
    ("teams", Target("url", "https://teams.microsoft.com")),  # not installed -> web
    ("example.com", Target("url", "https://example.com")),
    ("zzzzz", None),
])
def test_resolve(name, target):
    assert resolve(name, FAKE_APPS) == target


def test_open_dry_run():
    ok, msg = open_target(Target("app", "Safari"), dry_run=True)
    assert ok and msg == "[dry-run] open -a Safari"
