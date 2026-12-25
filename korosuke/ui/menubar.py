"""Menu bar app: icon shows state, menu shows what was heard/done, type a command, toggles, quit.

Voice runs on a background thread; the menu only reads UiState from a main-thread timer (PyObjC-safe).
"""
import os
import subprocess
import threading

import rumps

from .state import UiState, short


class MenuBarApp(rumps.App):
    def __init__(self, agent, session, settings, ptt_key: str, state: UiState):
        super().__init__(settings.agent_name, title=state.snapshot()["icon"], quit_button=None)
        self.agent, self.session, self.settings, self.state = agent, session, settings, state
        self.ptt_key = ptt_key
        self._drawn = -1
        from ..voice.session import hotkey_allowed
        self.hotkey_ok = hotkey_allowed()
        if settings.listen_mode == "continuous":
            self.talk_hint = ("Always listening — just say a command, e.g. “open WhatsApp”"
                              if not settings.require_wake_word else
                              f"Always listening — say “{settings.agent_name} …”")
        else:
            self.talk_hint = (f"Tap {ptt_key} to start/stop" if settings.talk_mode == "toggle"
                              else f"Hold {ptt_key} to talk")
        self.status_item = rumps.MenuItem(self.talk_hint if self.hotkey_ok
                                          else "⚠️ Hotkey blocked: grant Accessibility (click)")
        self.listen_item = rumps.MenuItem("▶︎ Start listening", callback=lambda _: (
            self.toggle_pause() if self.listener is not None else self.toggle_listen()), key="l")
        self.heard_item = rumps.MenuItem("Heard: —")
        self.result_item = rumps.MenuItem("Last: —")
        self.recent = rumps.MenuItem("Recent")
        self.dry_item = rumps.MenuItem("Dry run (don't act)", callback=self.toggle_dry)
        self.speak_item = rumps.MenuItem("Speak replies", callback=self.toggle_speak)
        self.dry_item.state = int(agent.router.dry_run)
        self.speak_item.state = int(session.speaker.enabled)
        from .. import login_item
        self.login_item = rumps.MenuItem("Start at login", callback=self.toggle_login)
        self.login_item.state = int(login_item.is_enabled())
        self.setup_item = rumps.MenuItem("Set up permissions…", callback=self.setup_permissions)
        self.mic_item = rumps.MenuItem("Test microphone…", callback=self.test_mic)
        self.window = None  # set by run_menubar
        self.listener = None  # ContinuousListener when listen_mode == continuous
        self._show_window = False  # set from SIGUSR1 (Dock icon clicked) — handled on the main thread
        self.menu = [rumps.MenuItem("Show Korosuke window", callback=lambda _: self.request_window()),
                     self.listen_item, self.status_item, self.heard_item, self.result_item, None,
                     rumps.MenuItem("Type a command…", callback=self.type_command, key="k"),
                     self.recent, None, self.dry_item, self.speak_item, self.login_item, self.setup_item, self.mic_item,
                     rumps.MenuItem("Open logs folder", callback=self.open_logs), None,
                     rumps.MenuItem(f"Quit {settings.agent_name}", callback=self.quit)]
        for item in (self.heard_item, self.result_item):
            item.set_callback(None)  # display-only rows
        self.status_item.set_callback(None if self.hotkey_ok else self.open_privacy)
        self.timer = rumps.Timer(self.redraw, 0.2)
        self.timer.start()
        if os.environ.get("KOROSUKE_APP") == "1":
            self._welcome = rumps.Timer(self.first_launch, 1.0)
            self._welcome.start()

    # ---- drawing (main thread) ----
    def request_window(self) -> None:
        self._show_window = True

    def redraw(self, _=None):
        if self._show_window and self.window is not None:
            self._show_window = False
            self.window.show()
        snap = self.state.snapshot()
        if snap["version"] == self._drawn:
            return
        if self.window is not None:
            self.window.update(snap)
        self._drawn = snap["version"]
        self.title = snap["icon"]
        self.status_item.title = {"listening": "Listening… stop talking or click Stop", "thinking": "Thinking…",
                                  "waiting": "Waiting for your answer (send / cancel)"}.get(
            snap["status"], self.talk_hint if self.hotkey_ok
            else "⚠️ Hotkey blocked: grant Accessibility (click)")
        if self.listener is not None:
            self.listen_item.title = "⏵ Resume listening" if snap["status"] == "paused" else "⏸ Pause listening"
        else:
            self.listen_item.title = "■ Stop listening" if snap["status"] == "listening" else "▶︎ Start listening"
        self.heard_item.title = "Heard: " + (short(snap["heard"]) or "—")
        self.result_item.title = "Last: " + (short(snap["result"]) or "—")
        if len(self.recent):  # rumps crashes clearing a submenu that was never filled
            self.recent.clear()
        for h in snap["history"] or ["(nothing yet)"]:
            self.recent.add(rumps.MenuItem(h))

    # ---- actions ----
    def type_command(self, _):
        w = rumps.Window(message="What should I do?", title=self.settings.agent_name, default_text="",
                         ok="Go", cancel="Cancel", dimensions=(360, 24))
        resp = w.run()
        if resp.clicked and resp.text.strip():
            threading.Thread(target=self._run_text, args=(resp.text.strip(),), daemon=True).start()

    def _run_text(self, text: str):
        self.state.update("heard", text)
        res = self.agent.handle(text)
        self.state.update("result", ("✓ " if res.ok else "· ") + res.message, waiting=self.agent.waiting)
        from ..voice.tts import speech_text
        self.session.speaker.say(speech_text(res))

    def toggle_listen(self, _=None):
        if self.listener is not None:
            self.listener.arm()  # continuous mode: "talk now" without saying the name
        else:
            self.session.toggle()

    def toggle_pause(self, _=None):
        if self.listener is None:
            return
        if self.listener.paused:
            self.listener.resume()
            self.session.speaker.say("Listening again.")
        else:
            self.listener.pause()
            self.state.update("paused")
            self.session.speaker.say("Paused. The microphone is off.")

    def toggle_dry(self, item):
        item.state = not item.state
        self.agent.router.dry_run = bool(item.state)
        if self.agent.router.email:
            self.agent.router.email.dry_run = bool(item.state)

    def toggle_speak(self, item):
        item.state = not item.state
        self.session.speaker.enabled = bool(item.state)
        if not item.state:
            self.session.speaker.stop()

    def test_mic(self, _):
        from ..setup_wizard import _av_status
        from ..voice.audio import level_bar, mic_test
        from ..voice.stt import audio_stats

        if _av_status() != "granted":
            if rumps.alert("Microphone is off for Korosuke",
                           "Turn ON Korosuke under Microphone in the Settings window, then quit and reopen Korosuke.",
                           ok="Open Settings", cancel="Later"):
                self.open_pane("Microphone")
            return
        rumps.alert("Microphone test", "After you click OK, say something for 4 seconds, e.g. “open notes”.")
        name, audio = mic_test(4.0, input_device=self.settings.input_device)
        st = audio_stats(audio)
        text = self.session.transcriber.transcribe(audio) if st["peak"] >= 1e-4 else ""
        if st["peak"] < 1e-4:
            verdict = ("Silence — no sound reached Korosuke. Check System Settings → Sound → Input "
                       "and that Korosuke is ON under Privacy → Microphone.")
        elif not text:
            verdict = "Sound arrived but no words were recognised. Speak a little closer, or pick another input."
        else:
            verdict = f"Heard: “{text}” ✅"
        rumps.alert("Microphone test result",
                    f"Input: {name}\nLevel: {level_bar(st['rms'])}  (boosted ×{self.session.transcriber.last_stats.get('gain', 1)})\n\n{verdict}")

    def ensure_mic(self):
        """Without microphone permission macOS silently feeds us zeros — so ask up front, every launch."""
        from ..setup_wizard import _av_request, _av_status

        st = _av_status()
        if st == "not asked":
            _av_request()  # shows “Korosuke would like to access the microphone” → Allow
            st = _av_status()
        print(f"[korosuke] mic permission after check: {st}", flush=True)
        from ..tools import keys
        ax = keys.trusted(prompt=True)  # shows "Korosuke would like to control this computer" if missing
        print(f"[korosuke] accessibility (needed to press Send / paste): {'granted' if ax else 'NOT granted'}", flush=True)
        if not ax:
            if rumps.alert("One more permission",
                           "To press Send in WhatsApp and paste text, turn ON “Korosuke” under Accessibility in the "
                           "Settings window, then quit and reopen Korosuke.", ok="Open Settings", cancel="Later"):
                self.open_pane("Accessibility")
        if st != "granted":
            if rumps.alert("Korosuke can't hear you",
                           "Microphone access is off, so I only get silence.\n\nTurn ON “Korosuke” under Microphone "
                           "in the Settings window, then quit and reopen Korosuke.", ok="Open Settings", cancel="Later"):
                self.open_pane("Microphone")

    def open_pane(self, name: str):
        subprocess.run(["open", f"x-apple.systempreferences:com.apple.preference.security?Privacy_{name}"], check=False)

    def toggle_login(self, item):
        from .. import login_item
        if item.state:
            login_item.disable()
        else:
            login_item.enable()
        item.state = int(login_item.is_enabled())

    def setup_permissions(self, _=None):
        from ..setup_wizard import missing, run_setup_gui

        if not missing():
            rumps.alert("All set", "Every permission is already allowed. ✅")
            return
        restart = run_setup_gui(lambda title, msg: rumps.alert(title, msg))
        if restart:
            rumps.alert("Almost done", "Quit Korosuke from the menu and open it again so the new permissions apply.")
        (self.settings.home / "app_setup_done").write_text("1")

    def first_launch(self, timer):
        timer.stop()
        self.ensure_mic()
        from ..setup_wizard import missing
        if not (self.settings.home / "app_setup_done").exists() and missing():
            if rumps.alert("Welcome to Korosuke 🐱", "Let's allow the microphone and a few other things "
                           "so I can work for you. It takes about a minute.", ok="Set up", cancel="Later"):
                self.setup_permissions()

    def open_privacy(self, _):
        subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"],
                       check=False)

    def open_logs(self, _):
        subprocess.run(["open", str(self.settings.home / "logs")], check=False)

    def quit(self, _):
        self.session.speaker.stop()
        rumps.quit_application()


_LOCK = None


def single_instance(path) -> bool:
    """True if we got the lock; False if another Korosuke menu bar is already running."""
    import fcntl
    global _LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    _LOCK = open(path, "w")
    try:
        fcntl.flock(_LOCK, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def run_menubar(agent, settings, no_speak: bool = False) -> None:
    if not single_instance(settings.home / "menubar.lock"):
        msg = "Korosuke is already running (look for 🐱 in the menu bar). Quit that one first."
        print(msg)
        if os.environ.get("KOROSUKE_APP") == "1":
            rumps.alert("Korosuke", msg)
        return
    from ..logs import CallLog
    from ..voice.audio import Recorder
    from ..voice.hotkey import KeyRouter, install, keycode
    from ..voice.session import VoiceSession, key_handlers
    from ..voice.stt import Transcriber
    from ..voice.tts import Speaker

    state = UiState()
    transcriber = Transcriber(settings.stt_model, settings.agent_name, CallLog(settings.home / "logs" / "calls.jsonl"))
    speaker = Speaker(settings.tts_voice, settings.tts_rate, enabled=settings.speak and not no_speak)

    def on_state(s, detail):
        state.update(s, detail, waiting=agent.waiting)

    session = VoiceSession(agent, None, transcriber, speaker, settings.agent_name, settings.wake_alias_list,
                           on_event=lambda e: None, on_state=on_state)
    session.recorder = Recorder(silence_s=settings.auto_stop_silence, on_auto_stop=session.release,
                                input_device=settings.input_device)
    app = MenuBarApp(agent, session, settings, settings.ptt_key, state)

    def notify(res):  # results that finish later (WhatsApp auto-send)
        from ..voice.tts import speech_text
        state.update("result", ("✓ " if res.ok else "· ") + res.message, waiting=agent.waiting)
        speaker.say(speech_text(res))
        print("[korosuke]", ("✓ " if res.ok else "· ") + res.message, flush=True)

    agent.router.notify = notify
    from .window import MainWindow
    continuous = settings.listen_mode == "continuous"
    if continuous:
        from ..voice.continuous import ContinuousListener
        from ..voice.tts import chime
        app.listener = ContinuousListener(agent, transcriber, speaker, settings.agent_name, settings.wake_alias_list,
                                          on_state=on_state, on_event=lambda e: print("[korosuke]", e, flush=True),
                                          follow_up_s=settings.follow_up_seconds, sound=chime,
                                          input_device=settings.input_device,
                                          require_wake_word=settings.require_wake_word)
    app.window = MainWindow(app.talk_hint,
                            on_toggle=app.toggle_listen,
                            on_command=lambda t: threading.Thread(target=app._run_text, args=(t,), daemon=True).start(),
                            on_test_mic=lambda: app.test_mic(None),
                            on_permissions=app.setup_permissions,
                            continuous=continuous, on_pause=app.toggle_pause)
    app.request_window()  # open the window on launch, like a normal app
    import signal
    signal.signal(signal.SIGUSR1, lambda *a: app.request_window())  # launcher: Dock icon clicked again
    ready = settings.home / "menubar.ready"  # tells the launcher it may now send SIGUSR1
    ready.write_text(str(os.getpid()))
    import atexit
    atexit.register(lambda: ready.unlink(missing_ok=True))
    if continuous:  # talk key = "talk now" (arm), no holding or second tap needed
        install(KeyRouter(keycode(settings.ptt_key),
                          lambda t: app.toggle_pause() if app.listener.paused else app.listener.arm(), lambda t: None))
    else:
        on_press, on_release = key_handlers(session, "KEY", settings.talk_mode)
        install(KeyRouter(keycode(settings.ptt_key), on_press, on_release))  # main thread, native monitors

    def background():
        from ..setup_wizard import _av_status
        print(f"[korosuke] mic permission: {_av_status()} | input: {session.recorder.device_name()}", flush=True)
        transcriber.warm_up()
        if app.listener is not None:
            try:
                app.listener.start()
                speaker.say(f"{settings.agent_name} is ready. Say {settings.agent_name}, then your command.")
            except Exception as e:  # mic unavailable: fall back to tap mode
                print(f"[korosuke] continuous listening failed: {e}", flush=True)
                app.listener = None
                speaker.say(f"{settings.agent_name} is ready")
        else:
            speaker.say(f"{settings.agent_name} is ready")

    threading.Thread(target=background, daemon=True).start()
    try:  # menu bar only: no Python rocket in the Dock
        import AppKit
        AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    except Exception:
        pass
    app.run()
