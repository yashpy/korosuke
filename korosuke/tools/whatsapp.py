"""WhatsApp messages: 'open whatsapp write mom "on my way"' -> map mom -> number -> prefilled chat -> confirm -> send.

The chat opens with the text typed in but NOT sent. Korosuke presses Return only after you say "send".
"""
import json
import re
import subprocess
import time
import urllib.parse
from pathlib import Path

from .email import as_quote, run_osascript

_QUOTE = re.compile(r"[\"“”‘’]([^\"“”‘’]+)[\"“”‘’]|(?<!\w)'([^']+)'(?!\w)")
_STOP = {"a", "an", "on", "via", "in", "message", "messages", "msg", "whatsapp", "saying", "that", "to", "the",
         "and", "please", "now", "text", "it", "by", "itself", "this", "again", "yourself", "automatically"}
_WHO = re.compile(r"\b(?:write|message|text|tell|send|ping|whatsapp)[\s,]+(?:to\s+)?(?P<rest>.+)", re.IGNORECASE)
_CONTENT = re.compile(r"(?:\bsaying\b|\bthat\b|\bto say\b|\basking(?:\s+(?:him|her|them))?\b"
                      r"|\band ask(?:\s+(?:him|her|them))?\b|\bask(?:\s+(?:him|her|them))?\b"
                      r"|\btell(?:ing)?\s+(?:him|her|them)\b|:)[\s,]*(?P<msg>.+)$", re.IGNORECASE)
_MSG_CUES = re.compile(r"\b(?:saying|send|message|write|tell|ask|asking|text|ping)\b", re.IGNORECASE)


def normalize_transcript(text: str) -> str:
    """Whisper often writes "WhatsApp" as "What's up" / "Whats app". Fix it when the sentence is about messaging."""
    pat = re.compile(r"\bwhat'?s[\s-]?(?:up|app)\b", re.IGNORECASE)
    if pat.search(text) and (_MSG_CUES.search(text) or any(
            re.search(rf"\b{re.escape(w)}\b", text, re.IGNORECASE) for w in _WORD_TO_REL)):
        return pat.sub("WhatsApp", text)
    return text


def parse_message(text: str) -> tuple[str | None, str | None]:
    """-> (who, message). Quoted text wins as the message; otherwise text after saying/that/':'."""
    t = re.sub(r"^\s*(?:open|launch|go to)\s+whats\s?app\s*[,.]?\s*(?:and\s+)?", "", normalize_transcript(text.strip()),
               flags=re.IGNORECASE)
    msg = None
    q = _QUOTE.search(t)
    if q:
        msg = (q.group(1) or q.group(2)).strip()
        t = (t[:q.start()] + " " + t[q.end():]).strip()
    else:
        c = _CONTENT.search(t)
        if c:
            msg = c.group("msg").strip()
            t = t[:c.start()].strip()
    who = None
    m = _WHO.search(t)
    if m:
        words = []
        for w in re.findall(r"[\w'.+-]+", m.group("rest")):
            if w.lower().strip(".,!?") in _STOP:
                if words:
                    break
                continue
            words.append(w)
            if len(words) == 3 or w.endswith((".", "?", "!")):  # a full stop ends the name
                break
        who = " ".join(w.strip(",.!?") for w in words) or None
        if who and msg is None:  # 'write dad hello' (no quotes/marker): name = first word ("my X" = two)
            rest_words = re.findall(r"\S+", m.group("rest"))
            while rest_words and rest_words[0].lower().strip(",.") in _STOP:
                rest_words.pop(0)
            name_end = rest_words[1 if rest_words and rest_words[0].lower() in {"my", "the"} else 0] if rest_words else ""
            if name_end.endswith((".", "?", "!")):
                return who, None  # "Send message to Baba. Bring WhatsApp." -> sentence ended: ask what to say
            take = 2 if rest_words and rest_words[0].lower() in {"my", "the"} else 1
            tail = [w for w in rest_words[take:] if w.lower() not in {"on", "whatsapp", "via"}]
            if tail:
                who, msg = " ".join(rest_words[:take]), " ".join(tail)
    if who is None and msg:
        # "ask Baba what's going on" -> the word right after ask/tell is the person
        m2 = re.search(r"\b(?:ask|asking|tell)\s+(?P<who>[\w']+)[\s,]+(?P<msg>.+)$", text, re.IGNORECASE)
        if m2 and m2.group("who").lower() not in _STOP | {"him", "her", "them", "me"}:
            who, msg = m2.group("who"), m2.group("msg").strip()
    return who, (msg or None)


# Family words -> names people commonly save in their phone (English + Indian languages).
RELATIONS: dict[str, list[str]] = {
    "mother": ["mother", "mom", "mommy", "mummy", "mumma", "mum", "maa", "ma", "aai", "amma", "ammi", "mama ji"],
    "father": ["father", "dad", "daddy", "papa", "pappa", "baba", "bapu", "pitaji", "abba", "appa", "pa"],
    "sister": ["sister", "didi", "di", "sis", "tai", "akka", "behen", "dii"],
    "brother": ["brother", "bhai", "bhaiya", "bhaiyya", "dada", "bro", "anna"],
    "grandmother": ["grandmother", "grandma", "aaji", "ajji", "dadi", "nani", "aji"],
    "grandfather": ["grandfather", "grandpa", "ajoba", "dadu", "nanu", "aba"],
}
_WORD_TO_REL = {w: rel for rel, words in RELATIONS.items() for w in words}


def name_candidates(who: str) -> list[str]:
    """'mother' -> ['mother', 'mom', 'mummy', 'aai', …]; 'Priya' -> ['Priya']."""
    key = re.sub(r"^(?:my|the)\s+", "", who.lower().strip())
    rel = _WORD_TO_REL.get(key)
    return [key] + [w for w in RELATIONS[rel] if w != key] if rel else [key]


def normalize_phone(raw: str, default_cc: str = "") -> str | None:
    s = raw.strip()
    digits = re.sub(r"\D", "", s)
    if len(digits) < 7:
        return None
    if s.startswith("+") or s.startswith("00"):
        return digits[2:] if s.startswith("00") else digits
    return (default_cc.lstrip("+") + digits) if default_cc and len(digits) <= 10 else digits


def contacts_search(names: list[str]) -> list[tuple[str, list[str]]]:
    """macOS Contacts (Apple framework, not AppleScript): -> [(contact name, [phones, mobile first])].
    Matches first/last name and nickname. Asks for Contacts permission the first time."""
    import threading

    import Contacts as C

    store = C.CNContactStore.alloc().init()
    if C.CNContactStore.authorizationStatusForEntityType_(C.CNEntityTypeContacts) == 0:
        done = threading.Event()
        store.requestAccessForEntityType_completionHandler_(C.CNEntityTypeContacts, lambda ok, err: done.set())
        done.wait(60)
    keys = [C.CNContactGivenNameKey, C.CNContactFamilyNameKey, C.CNContactNicknameKey, C.CNContactPhoneNumbersKey,
            C.CNContactOrganizationNameKey]
    found: dict[str, tuple[str, list[str]]] = {}
    for n in names:
        contacts, _err = store.unifiedContactsMatchingPredicate_keysToFetch_error_(
            C.CNContact.predicateForContactsMatchingName_(n), keys, None)
        for c in contacts or []:
            nums = list(c.phoneNumbers() or [])
            if not nums:
                continue
            rank = lambda lv: 0 if any(k in str(lv.label() or "").lower() for k in ("mobile", "iphone", "main")) else 1
            phones = [str(lv.value().stringValue()) for lv in sorted(nums, key=rank)]
            name = " ".join(x for x in (str(c.givenName() or ""), str(c.familyName() or "")) if x) \
                or str(c.nickname() or "") or str(c.organizationName() or "")
            found.setdefault(str(c.identifier()), (name, phones))
    return list(found.values())


class PhoneBook:
    """name -> phone digits (international, no '+'). ~/.korosuke/phones.json first, then macOS Contacts.
    Family words are expanded ("mother" also tries Mom, Mummy, Aai, Maa …)."""

    def __init__(self, path: Path, use_mac_contacts: bool = True, runner=run_osascript, default_cc: str = "",
                 aliases=lambda: {}, contacts_fn=None):
        self.path, self.use_mac, self.runner, self.cc, self.aliases = path, use_mac_contacts, runner, default_cc, aliases
        self.contacts_fn = contacts_fn

    def local(self) -> dict[str, str]:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def save(self, who: str, phone: str) -> str | None:
        n = normalize_phone(phone, self.cc)
        if n:
            data = self.local()
            data[who.lower().strip()] = n
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=2))
        return n

    def people(self, who: str) -> tuple[list[tuple[str, str]], str]:
        """-> ([(display name, phone digits)], what to call them). One entry per contact (best number)."""
        key = re.sub(r"^(?:my|the)\s+", "", who.lower().strip())
        aliases = self.aliases()
        display = aliases.get(key, who)
        names = [display] if display.lower() != key else name_candidates(key)
        for cand in names:
            alias = aliases.get(cand.lower())
            if alias and alias.lower() not in [n.lower() for n in names]:
                names.append(alias)
        local = self.local()
        for n in [key] + [x.lower() for x in names]:
            if n in local:
                return [(display, local[n])], display
        if (num := normalize_phone(who, self.cc)) and re.fullmatch(r"[+\d\s().-]+", who):
            return [(who, num)], who
        if not self.use_mac:
            return [], display
        try:
            hits = (self.contacts_fn or contacts_search)(names)
        except Exception:
            hits = self._applescript_search(display)
        out = []
        for name, phones in hits:
            nums = [n for n in (normalize_phone(p, self.cc) for p in phones) if n]
            if nums:
                out.append((name, nums[0]))
        wanted = {n.lower() for n in names}
        exact = [x for x in out if x[0].lower() in wanted or x[0].lower().split()[0] in wanted]
        if _WORD_TO_REL.get(key) and display.lower() == key:
            return exact, display  # family words: exact names only ("ma" must not match "Mark")
        return (exact or out), display  # exact matches beat partial ones

    def lookup(self, who: str) -> tuple[list[str], str]:
        """Back-compat: -> (phones, display)."""
        people, display = self.people(who)
        return list(dict.fromkeys(p for _, p in people)), (people[0][0] if len(people) == 1 else display)

    def _applescript_search(self, display: str) -> list[tuple[str, list[str]]]:
        ok, out = self.runner(f'''tell application "Contacts"
  set out to {{}}
  repeat with p in (every person whose name contains {as_quote(display)})
    repeat with ph in phones of p
      set end of out to (value of ph as text)
    end repeat
  end repeat
  set AppleScript's text item delimiters to linefeed
  return out as text
end tell''')
        return [(display, out.splitlines())] if ok and out.strip() else []


def chat_url(phone: str, text: str) -> str:
    return "whatsapp://send?" + urllib.parse.urlencode({"phone": phone, "text": text}, quote_via=urllib.parse.quote)


def open_chat(phone: str, text: str, run=subprocess.run) -> tuple[bool, str]:
    p = run(["open", chat_url(phone, text)], capture_output=True, text=True, timeout=15)
    return (p.returncode == 0, p.stderr.strip())


def search_chat_script(name: str) -> str:
    """Kept for reference/tests: the key sequence used by open_chat_by_name."""
    return ('tell application "WhatsApp" to activate\ndelay 0.8\n'
            'tell application "System Events"\n'
            '  keystroke "f" using command down\n  delay 0.4\n'
            '  keystroke "a" using command down\n'
            f'  keystroke {as_quote(name)}\n  delay 1.3\n'
            '  key code 36\n  delay 1.0\n'
            'end tell')


def open_chat_by_name(name: str, text: str, keys=None) -> tuple[bool, str]:
    """WhatsApp's own search (⌘F → name → Return opens top chat), then paste the message — NOT sent."""
    from . import keys as K

    keys = keys or K
    try:
        keys.require()
    except keys.NeedsAccessibility as e:
        return False, str(e)
    keys.activate("WhatsApp")
    keys.press(keys.F, keys.CMD)
    time.sleep(0.4)
    keys.press(keys.A, keys.CMD)
    keys.type_text(name)
    time.sleep(1.3)
    keys.press(keys.RETURN)  # opens the top search result
    time.sleep(1.0)
    keys.type_text(text)     # typed into the chat box, not sent
    return True, ""


WHATSAPP_ID = "net.whatsapp.WhatsApp"


def frontmost_bundle() -> str:
    try:
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(app.bundleIdentifier() or "") if app else ""
    except Exception:
        return ""


def wait_until(cond, timeout: float, step: float = 0.2, sleep=time.sleep, clock=time.monotonic) -> bool:
    end = clock() + timeout
    while clock() < end:
        if cond():
            return True
        sleep(step)
    return cond()


def press_send(keys=None, front=frontmost_bundle, settle: float = 1.2, sleep=time.sleep) -> tuple[bool, str]:
    """Press Return in WhatsApp — only if WhatsApp is really the front app (never type into another app)."""
    from . import keys as K

    keys = keys or K
    try:
        keys.require()
    except keys.NeedsAccessibility as e:
        return False, str(e)
    for attempt in range(3):
        keys.activate("WhatsApp", wait=0.5)
        if wait_until(lambda: front() == WHATSAPP_ID, timeout=3.0, sleep=sleep):
            break
    else:
        return False, "WhatsApp didn't come to the front, so I didn't press anything."
    sleep(settle)  # let the chat finish loading the typed text
    if front() != WHATSAPP_ID:
        return False, "Another app jumped in front, so I didn't press Send."
    keys.press(keys.RETURN)
    return True, ""
