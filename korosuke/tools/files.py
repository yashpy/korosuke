"""Find files with Spotlight (mdfind) and show them in Finder. Read-only."""
import re
import subprocess
from pathlib import Path

KINDS = {"pdf": "pdf", "pdfs": "pdf", "image": "public.image", "images": "public.image", "photo": "public.image",
         "photos": "public.image", "picture": "public.image", "pictures": "public.image", "video": "public.movie",
         "videos": "public.movie", "presentation": "public.presentation", "slides": "public.presentation",
         "spreadsheet": "public.spreadsheet", "excel": "public.spreadsheet", "word": "org.openxmlformats.wordprocessingml.document",
         "document": "public.content", "doc": "public.content", "folder": "public.folder", "code": "public.source-code"}


def parse_find(text: str) -> tuple[str | None, str | None]:
    """'find my resume pdf' -> ('resume', 'pdf'). -> (name words, kind)."""
    t = re.sub(r"^\s*(?:please\s+)?(?:find|search(?:\s+for)?|locate|where(?:'s| is)|show me|look for)\s+", "", text,
               flags=re.IGNORECASE)
    t = re.sub(r"\b(?:in|on|using|with)\s+(?:the\s+)?finder\b|\bon my (?:mac|computer|laptop)\b|\bfiles?\b|\bfile named\b"
               r"|\bcalled\b|\bnamed\b", " ", t, flags=re.IGNORECASE)
    kind = None
    words = []
    for w in re.findall(r"[\w.-]+", t):
        lw = w.lower()
        if lw in KINDS and kind is None:
            kind = KINDS[lw]
        elif lw not in {"my", "the", "a", "an", "all", "for", "me", "from", "of", "about", "with"}:
            words.append(w)
    return (" ".join(words) or None), kind


def spotlight(name: str | None, kind: str | None, limit: int = 10, run=subprocess.run,
              home: Path = Path.home()) -> list[str]:
    q = []
    if name:
        q.append(f'kMDItemDisplayName == "*{name.replace(chr(34), "")}*"cd')
    if kind == "pdf":
        q.append('kMDItemContentType == "com.adobe.pdf"')
    elif kind:
        q.append(f'kMDItemContentTypeTree == "{kind}"')
    if not q:
        return []
    p = run(["mdfind", "-onlyin", str(home), " && ".join(q)], capture_output=True, text=True, timeout=20)
    paths = [x for x in p.stdout.splitlines() if x and "/Library/" not in x and "/." not in x]
    paths.sort(key=lambda x: Path(x).stat().st_mtime if Path(x).exists() else 0, reverse=True)
    return paths[:limit]


def reveal(path: str, run=subprocess.run) -> None:
    run(["open", "-R", path], capture_output=True, timeout=10)
