import plistlib
import subprocess
from pathlib import Path

import pytest

from korosuke import login_item
from korosuke import setup_wizard as w

ROOT = Path(__file__).resolve().parent.parent


def test_login_item_toggle(tmp_path):
    assert not login_item.is_enabled(tmp_path)
    p = login_item.enable(tmp_path)
    data = plistlib.loads(p.read_bytes())
    assert data["ProgramArguments"] == ["/usr/bin/open", "-b", "com.korosuke.agent"] and data["RunAtLoad"]
    login_item.disable(tmp_path)
    assert not login_item.is_enabled(tmp_path)


def test_host_is_korosuke_inside_app(monkeypatch):
    monkeypatch.setenv("KOROSUKE_APP", "1")
    assert w.host_app() == "Korosuke"


def test_gui_setup_requests_missing_and_opens_settings(monkeypatch):
    calls, alerts, opened, scripts = [], [], [], []
    def perm(key, st, restart):
        box = {"s": st}
        def req():
            calls.append(key)
            box["s"] = "granted" if not restart else "not asked"  # Settings toggles need the user
        return w.Perm(key, key, "why", lambda: box["s"], req, w.PANE + key, restart)
    monkeypatch.setattr(w, "PERMS", [perm("mic", "not asked", False), perm("ax", "not asked", True),
                                     perm("ok", "granted", False)])
    restart = w.run_setup_gui(lambda t, m: alerts.append(t), open_fn=opened.append,
                              osascript=lambda s: scripts.append(s))
    assert calls == ["mic", "ax"] and opened == [w.PANE + "ax"] and restart
    assert alerts[:2] == ["Next: mic", "Next: ax"] and len(scripts) == len(w.AUTOMATION)


def test_single_instance_lock(tmp_path):
    from korosuke.ui import menubar
    lock = tmp_path / "m.lock"
    assert menubar.single_instance(lock)
    code = ("import fcntl,sys; f=open(sys.argv[1],'w')\n"
            "try:\n fcntl.flock(f, fcntl.LOCK_EX|fcntl.LOCK_NB); print('got')\nexcept OSError: print('busy')")
    out = subprocess.run(["python3", "-c", code, str(lock)], capture_output=True, text=True).stdout.strip()
    assert out == "busy"


def test_build_script_and_launcher_present():
    script = (ROOT / "packaging" / "build_app.sh").read_text()
    assert '"LSUIElement": False' in script and "NSMicrophoneUsageDescription" in script and "codesign" in script
    swift = (ROOT / "packaging" / "launcher.swift").read_text()
    assert '"--menubar"' in swift and "KOROSUKE_APP" in swift and "SIGUSR1" in swift


@pytest.mark.skipif(not Path("/Applications/Korosuke.app").exists(), reason="app not installed")
def test_installed_app_bundle():
    app = Path("/Applications/Korosuke.app/Contents")
    info = plistlib.loads((app / "Info.plist").read_bytes())
    assert info["CFBundleIdentifier"] == "com.korosuke.agent" and info["LSUIElement"] is False
    runtime = Path((app / "Resources" / "project_path.txt").read_text().strip())
    assert (runtime / "korosuke" / "__init__.py").exists() and (runtime / ".venv" / "bin" / "python").exists()
    assert "Desktop" not in str(runtime) and "Documents" not in str(runtime)  # macOS-protected folders
    assert subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app.parent)]).returncode == 0
