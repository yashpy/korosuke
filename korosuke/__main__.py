import signal

# The app launcher sends SIGUSR1 ("show your window") — catch it before anything else loads,
# because an unhandled SIGUSR1 terminates the process. The menu bar replaces this handler later.
signal.signal(signal.SIGUSR1, lambda *a: None)

from .cli import main  # noqa: E402

raise SystemExit(main())
