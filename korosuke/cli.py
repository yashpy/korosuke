"""Text interface for v1. Voice (step 2) feeds transcripts into the same path."""
import argparse
import json

from .agent import build_agent
from .config import get_settings
from .wake import detect_wake


def main(argv: list[str] | None = None) -> int:
    s = get_settings()
    p = argparse.ArgumentParser(prog="korosuke", description=f"{s.agent_name}: local desktop agent")
    p.add_argument("command", nargs="*", help="one-shot command; omit for interactive mode")
    p.add_argument("--dry-run", action="store_true", help="print actions instead of running them")
    p.add_argument("--explain", action="store_true", help="show hybrid match scores")
    p.add_argument("--wake", action="store_true", help=f"require wake word (\"hey {s.agent_name}\"), like voice mode")
    p.add_argument("--voice", action="store_true", help=f"voice: tap {s.ptt_key} to start/stop talking")
    p.add_argument("--audio", metavar="FILE", help="run a recorded audio file as a spoken command")
    p.add_argument("--no-speak", action="store_true", help="don't speak replies")
    p.add_argument("--menubar", action="store_true", help="run as a menu bar app with push-to-talk")
    p.add_argument("--add-google-account", metavar="NAME", help="sign in to a Google account (Gmail + Calendar)")
    p.add_argument("--list-google-accounts", action="store_true")
    p.add_argument("--history", type=int, metavar="N", help="show the last N actions")
    p.add_argument("--setup", action="store_true", help="one-time macOS permission setup (shows each prompt)")
    p.add_argument("--permissions", action="store_true", help="show permission status (no prompts)")
    p.add_argument("--routines", action="store_true", help="list scheduled routines")
    p.add_argument("--remove-routine", metavar="NAME")
    p.add_argument("--run-routine", metavar="NAME", help="run a routine now (launchd calls this)")
    a = p.parse_args(argv)

    if a.setup or a.permissions:
        from .setup_wizard import print_report, run_setup

        run_setup() if a.setup else print_report()
        return 0

    if a.history:
        import datetime

        from .planner import ActionLog

        for r in ActionLog(s.home / "logs" / "actions.jsonl").tail(a.history):
            t = datetime.datetime.fromtimestamp(r["ts"]).strftime("%m-%d %H:%M")
            print(f"{t} {'✓' if r['ok'] else '·'} [{r['intent']}] {r['step']} → {r['message'].splitlines()[0][:80]}")
        return 0

    if a.routines or a.remove_routine:
        from .routines import LaunchdScheduler, RoutineStore

        store = RoutineStore(s.home / "routines.json")
        if a.remove_routine:
            gone = store.remove(a.remove_routine) | LaunchdScheduler(log_dir=s.home / "logs").uninstall(a.remove_routine)
            print("Removed." if gone else "No such routine.")
        for r in store.all().values():
            print(f"• {r.name}: {r.when} → {r.command}")
        if not store.all():
            print("(no routines)")
        return 0

    if a.add_google_account or a.list_google_accounts:
        from .google_auth import GoogleAccounts

        acc = GoogleAccounts(s.google_dir)
        if a.add_google_account:
            print("Saved token:", acc.add(a.add_google_account))
        print("Google accounts:", ", ".join(acc.labels()) or "(none)")
        return 0

    router = build_agent(s, dry_run=a.dry_run or None)
    router.router.notify = lambda res: print(("✓ " if res.ok else "· ") + res.message, flush=True)

    if a.run_routine:
        from .routines import RoutineStore, notify, run_routine
        from .voice.tts import Speaker, speech_text

        r = RoutineStore(s.home / "routines.json").all().get(a.run_routine)
        if r is None:
            print(f"No routine {a.run_routine!r}")
            return 1
        res = run_routine(router, r, s.home / "briefs", s.agent_name)
        print(res.message)
        notify(s.agent_name, (res.data.get("speak") or res.message)[:220])
        if s.speak and not a.no_speak:
            sp = Speaker(s.tts_voice, s.tts_rate)
            sp.say(speech_text(res))
            sp.wait()
        return 0

    if a.menubar:
        from .ui.menubar import run_menubar

        run_menubar(router, s, no_speak=a.no_speak)
        return 0

    if a.voice or a.audio:
        return _voice(s, router, a)

    def run(line: str) -> None:
        if a.wake:
            w = detect_wake(line, s.agent_name, s.wake_alias_list)
            if not w.woke:
                print(f"(ignored: no wake word, score {w.score:.2f})")
                return
            line = w.command
        res = router.handle(line)
        print(("✓ " if res.ok else "· ") + res.message)
        if a.explain:
            print(json.dumps(res.data.get("decision"), indent=2))

    if a.command:
        run(" ".join(a.command))
        if router.pending is not None:
            print(f"(one-shot mode can't wait for 'send': press Send in {router.pending.backend.name}, "
                  f"or use interactive/--voice mode to confirm by voice)")
        return 0
    print(f"{s.agent_name} ready. Type a command (Ctrl-D to quit).")
    while True:
        try:
            line = input("> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if line.strip():
            run(line)


def _voice(s, router, a) -> int:
    from pathlib import Path

    from .logs import CallLog
    from .voice.session import VoiceSession, run_push_to_talk
    from .voice.stt import Transcriber
    from .voice.tts import Speaker

    transcriber = Transcriber(s.stt_model, s.agent_name, CallLog(s.home / "logs" / "calls.jsonl"))
    speaker = Speaker(s.tts_voice, s.tts_rate, enabled=s.speak and not a.no_speak)

    if a.audio:
        from .voice.tts import chime  # noqa: F401  (no chimes for file mode)
        session = VoiceSession(router, None, transcriber, speaker, s.agent_name, s.wake_alias_list,
                               sound=lambda _n: None)
        session.process(Path(a.audio))
        speaker.wait()
        return 0

    from .voice.audio import Recorder

    print(f"Loading speech model {s.stt_model!r} (first run downloads it)…")
    transcriber.warm_up()
    session = VoiceSession(router, None, transcriber, speaker, s.agent_name, s.wake_alias_list)
    session.recorder = Recorder(silence_s=s.auto_stop_silence, on_auto_stop=session.release,
                                input_device=s.input_device)
    from .voice.session import HOTKEY_HELP, hotkey_allowed

    if not hotkey_allowed():
        print("⚠️ " + HOTKEY_HELP)
    how = (f"Tap [{s.ptt_key}] to start, tap again (or stop talking) to send" if s.talk_mode == "toggle"
           else f"Hold [{s.ptt_key}] and speak; release to send")
    print(f"{s.agent_name} listening. {how}. Ctrl-C to quit.")
    speaker.say(f"{s.agent_name} is ready")
    try:
        run_push_to_talk(session, s.ptt_key, s.talk_mode)
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
