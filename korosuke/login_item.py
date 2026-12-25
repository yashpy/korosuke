"""Start Korosuke when you log in (a LaunchAgent that opens the app). Toggled from the menu bar."""
import plistlib
from pathlib import Path

LABEL = "com.korosuke.agent.login"


def plist_path(agents_dir: Path | None = None) -> Path:
    return (agents_dir or Path.home() / "Library" / "LaunchAgents") / f"{LABEL}.plist"


def is_enabled(agents_dir: Path | None = None) -> bool:
    return plist_path(agents_dir).exists()


def enable(agents_dir: Path | None = None) -> Path:
    p = plist_path(agents_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(plistlib.dumps({"Label": LABEL, "ProgramArguments": ["/usr/bin/open", "-b", "com.korosuke.agent"],
                                  "RunAtLoad": True}))
    return p


def disable(agents_dir: Path | None = None) -> None:
    plist_path(agents_dir).unlink(missing_ok=True)
