"""Apps pinned in the Dock (the bar at the bottom). Read from the Dock's own preferences file."""
import plistlib
import urllib.parse
from pathlib import Path

DOCK_PLIST = Path.home() / "Library" / "Preferences" / "com.apple.dock.plist"


def dock_apps(path: Path = DOCK_PLIST) -> list[str]:
    """App names in Dock order. Finder is always first (it's in the Dock but not in the file)."""
    names = ["Finder"]
    try:
        data = plistlib.loads(path.read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return names
    for tile in data.get("persistent-apps", []):
        td = tile.get("tile-data", {})
        label = td.get("file-label")
        url = urllib.parse.unquote(td.get("file-data", {}).get("_CFURLString", ""))
        if not label and url.endswith(".app/"):
            label = Path(url.rstrip("/")).stem
        if label and label not in names:
            names.append(label)
    return names
