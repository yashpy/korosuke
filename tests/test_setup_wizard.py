from korosuke import setup_wizard as w


def fake_perms(monkeypatch, states):
    calls = []
    perms = []
    for key, st, restart in states:
        box = {"s": st}
        def req(box=box, key=key):
            calls.append(key)
            box["s"] = "granted"
        perms.append(w.Perm(key, key.title(), "why", lambda box=box: box["s"], req, w.PANE + key, restart))
    monkeypatch.setattr(w, "PERMS", perms)
    return calls


def test_setup_requests_only_missing(monkeypatch, capsys):
    calls = fake_perms(monkeypatch, [("mic", "not asked", False), ("ax", "granted", True), ("screen", "denied", True)])
    monkeypatch.setattr(w, "host_app", lambda: "Terminal")
    opened, scripts = [], []
    class R: returncode = 0; stderr = ""
    w.run_setup(input_fn=lambda _p="": "", open_fn=opened.append, osascript=lambda s: (scripts.append(s), R())[1])
    out = capsys.readouterr().out
    assert calls == ["mic"]                        # granted skipped; denied -> Settings, not a prompt
    assert opened == [w.PANE + "screen"]
    assert len(scripts) == len(w.AUTOMATION)
    assert "Quit Terminal completely" in out


def test_setup_warns_inside_claude(monkeypatch, capsys):
    calls = fake_perms(monkeypatch, [("mic", "not asked", False)])
    monkeypatch.setattr(w, "host_app", lambda: "Claude")
    w.run_setup(input_fn=lambda _p="": "n", open_fn=lambda u: None, osascript=lambda s: None)
    assert calls == [] and "open the macOS Terminal app" in capsys.readouterr().out


def test_report_never_prompts(monkeypatch, capsys):
    calls = fake_perms(monkeypatch, [("mic", "not asked", False), ("ax", "granted", True)])
    w.print_report()
    out = capsys.readouterr().out
    assert calls == [] and "⬜ Mic" in out and "✅ Ax" in out


def test_host_app_detection(monkeypatch):
    monkeypatch.setenv("__CFBundleIdentifier", "com.apple.Terminal")
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    assert w.host_app() == "Terminal"
    monkeypatch.setenv("__CFBundleIdentifier", "com.anthropic.claudefordesktop")
    assert w.host_app() == "Claude"
