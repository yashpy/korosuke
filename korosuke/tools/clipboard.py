"""Clipboard -> app. Code editors get a real file (reliable, saved); other apps get a paste (Cmd+V)."""
import datetime as dt
import re
import subprocess
from pathlib import Path

from .email import as_quote, run_osascript

FILE_EDITORS = {"Visual Studio Code", "Kiro", "Cursor", "Xcode", "Sublime Text", "TextEdit", "Zed", "PyCharm",
                "PyCharm CE", "IntelliJ IDEA", "BBEdit", "Nova"}

LANG_EXT = {"python": ".py", "javascript": ".js", "typescript": ".ts", "java": ".java", "c++": ".cpp", "cpp": ".cpp",
            "c#": ".cs", "golang": ".go", "go": ".go", "rust": ".rs", "html": ".html", "css": ".css", "sql": ".sql",
            "bash": ".sh", "shell": ".sh", "json": ".json", "markdown": ".md", "swift": ".swift", "ruby": ".rb",
            "kotlin": ".kt", "yaml": ".yaml", "php": ".php", "r": ".r"}


def read_clipboard(run=subprocess.run) -> str:
    return run(["pbpaste"], capture_output=True, text=True, timeout=5).stdout


def guess_ext(command: str, content: str) -> str:
    words = command.lower()
    for lang, ext in LANG_EXT.items():
        if re.search(rf"(?<![\w+#]){re.escape(lang)}(?![\w+#])", words) and lang not in {"go", "r"}:
            return ext
    c = content
    if re.search(r"^\s*(def |import |from \w+ import |class \w+:|print\()", c, re.M):
        return ".py"
    if re.search(r"^\s*(function |const |let |import .* from |export )", c, re.M):
        return ".js"
    if re.search(r"^\s*(#include|int main\s*\()", c, re.M):
        return ".cpp"
    if re.search(r"^\s*(public class|package \w+;)", c, re.M):
        return ".java"
    if c.lstrip().startswith(("<!DOCTYPE", "<html")):
        return ".html"
    if c.lstrip().startswith(("{", "[")):
        return ".json"
    return ".txt"


def write_snippet(content: str, ext: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"snippet-{dt.datetime.now():%Y%m%d-%H%M%S}{ext}"
    path.write_text(content if content.endswith("\n") else content + "\n", encoding="utf-8")
    return path


def open_file_with(app: str, path: Path, run=subprocess.run) -> tuple[bool, str]:
    p = run(["open", "-a", app, str(path)], capture_output=True, text=True, timeout=15)
    return (p.returncode == 0, p.stderr.strip() or f"Opened {path.name} in {app}")


def paste_script(app: str) -> str:
    return (f"tell application {as_quote(app)} to activate\ndelay 0.6\n"
            'tell application "System Events" to keystroke "v" using command down')


def paste_into(app: str, keys=None) -> tuple[bool, str]:
    from . import keys as K

    keys = keys or K
    try:
        keys.require()
    except keys.NeedsAccessibility as e:
        return False, str(e)
    keys.activate(app, wait=0.6)
    keys.press(keys.V, keys.CMD)
    return True, f"Pasted the clipboard into {app}"
