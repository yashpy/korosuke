"""Search the web or ask an AI: builds the right URL and opens it in your default browser.

"search for best laptops 2026"      -> Google
"search youtube for lofi music"      -> YouTube
"ask claude how do black holes work" -> claude.ai with the question typed in
"ask chatgpt …" / "search perplexity …" likewise
"""
import re
import subprocess
import urllib.parse

ENGINES = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "claude": "https://claude.ai/new?q={q}",
    "chatgpt": "https://chatgpt.com/?q={q}",
    "perplexity": "https://www.perplexity.ai/search?q={q}",
    "bing": "https://www.bing.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
    "maps": "https://www.google.com/maps/search/{q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "github": "https://github.com/search?q={q}",
}
_ENGINE_ALIASES = {"you tube": "youtube", "yt": "youtube", "chat gpt": "chatgpt", "gpt": "chatgpt",
                   "google maps": "maps", "map": "maps", "wiki": "wikipedia", "ddg": "duckduckgo"}
_NAMES = sorted(list(ENGINES) + list(_ENGINE_ALIASES), key=len, reverse=True)
_ENG = "|".join(re.escape(n) for n in _NAMES)


def parse_search(text: str) -> tuple[str, str | None]:
    """-> (engine, query). Engine defaults to google; query None if nothing to search."""
    t = text.strip().rstrip("?.! ")
    engine = "google"
    patterns = [
        rf"^(?:please\s+)?(?:ask|tell)\s+(?P<e>{_ENG})\s+(?:to\s+|about\s+|that\s+)?(?P<q>.+)$",
        rf"^(?:please\s+)?(?:search|look\s+up|find|google)\s+(?:on\s+|in\s+)?(?P<e>{_ENG})\s+(?:for\s+|about\s+)?(?P<q>.+)$",
        rf"^(?:please\s+)?(?:search|look\s+up|find)\s+(?:for\s+)?(?P<q>.+?)\s+(?:on|in|using)\s+(?P<e>{_ENG})$",
        rf"^(?:please\s+)?(?:open\s+)?(?P<e>{_ENG})\s+(?:and\s+)?(?:search|look\s+up)\s+(?:for\s+)?(?P<q>.+)$",
        r"^(?:please\s+)?(?:search(?:\s+the\s+(?:web|internet))?|google|look\s+up|search\s+online)\s+(?:for\s+|about\s+)?(?P<q>.+)$",
    ]
    for p in patterns:
        m = re.match(p, t, re.IGNORECASE)
        if m:
            e = (m.groupdict().get("e") or "google").lower()
            engine = _ENGINE_ALIASES.get(e, e)
            q = m.group("q").strip(" '\"“”")
            return engine, (q or None)
    return engine, None


def search_url(engine: str, query: str) -> str:
    tmpl = ENGINES.get(engine, ENGINES["google"])
    return tmpl.format(q=urllib.parse.quote(query))


def open_url(url: str, run=subprocess.run) -> tuple[bool, str]:
    p = run(["open", url], capture_output=True, text=True, timeout=15)
    return p.returncode == 0, p.stderr.strip()
