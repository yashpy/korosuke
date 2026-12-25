"""Long-term memory: facts, preferences, your name, and contacts. Searched with the same hybrid BM25+semantic index.

"remember my professor's email is lee@school.edu" -> contacts.json (so "email my professor" just works)
"remember I prefer short emails"               -> preference (fed into every email draft)
"remember my name is Alex"                  -> name (email sign-off)
"""
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .hybrid import HybridIndex
from .tools.email import EMAIL_RE


@dataclass
class Memory:
    text: str
    kind: str  # fact | preference | name | contact
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    created: float = field(default_factory=time.time)


_LEAD = re.compile(r"^\s*(?:please\s+)?(?:remember|note|don'?t forget|keep in mind|save|memorize)(?:\s+that)?\s+",
                   re.IGNORECASE)
_CONTACT = re.compile(r"(?:my\s+)?(?P<who>[\w .'-]+?)(?:'s|s')?\s+(?:e-?mail|mail)(?:\s+address)?\s+is\s+(?P<addr>\S+@\S+)",
                      re.IGNORECASE)
_PHONE = re.compile(r"(?:my\s+)?(?P<who>[\w .'-]+?)(?:'s|s')?\s+(?:phone|number|mobile|cell|whats\s?app)(?:\s+number)?"
                    r"\s+is\s+(?P<num>\+?[\d][\d\s().-]{6,})", re.IGNORECASE)
_ALIAS = re.compile(r"^(?:by\s+)?['\"]?(?P<a>[\w .'-]{1,30}?)['\"]?\s+(?:means|is short for|refers to|i mean)\s+['\"]?(?P<b>[^'\"]+?)['\"]?$",
                    re.IGNORECASE)
_NAME = re.compile(r"\bmy name is\s+(?P<name>[A-Za-z][\w'-]*(?:\s+[A-Za-z][\w'-]*)?)", re.IGNORECASE)
_PREF = re.compile(r"\b(i prefer|i like|i want|always|never|please use|call me|sign (?:my )?e-?mails?)\b", re.IGNORECASE)


def strip_lead(text: str) -> str:
    return _LEAD.sub("", text).strip(" .")


class MemoryStore:
    def __init__(self, path: Path, contacts_path: Path, embedder=None, phonebook=None):
        self.path, self.contacts_path, self.embedder = path, contacts_path, embedder
        self.phonebook = phonebook  # tools.whatsapp.PhoneBook

    def all(self) -> list[Memory]:
        if not self.path.exists():
            return []
        return [Memory(**m) for m in json.loads(self.path.read_text(encoding="utf-8"))]

    def _write(self, items: list[Memory]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([asdict(m) for m in items], indent=2, ensure_ascii=False), encoding="utf-8")

    def _save_contact(self, who: str, addr: str) -> None:
        data = json.loads(self.contacts_path.read_text()) if self.contacts_path.exists() else {}
        data[who.lower().strip()] = addr
        self.contacts_path.parent.mkdir(parents=True, exist_ok=True)
        self.contacts_path.write_text(json.dumps(data, indent=2))

    def remember(self, text: str) -> Memory:
        body = strip_lead(text)
        items = self.all()
        if (m := _CONTACT.search(body)) and EMAIL_RE.fullmatch(m.group("addr").strip(".,")):
            who, addr = re.sub(r"^(?:my|the)\s+", "", m.group("who").strip(), flags=re.I), m.group("addr").strip(".,")
            self._save_contact(who, addr)
            mem = Memory(f"{who}'s email is {addr}", "contact")
        elif self.phonebook is not None and (m := _PHONE.search(body)):
            who = re.sub(r"^(?:my|the)\s+", "", m.group("who").strip(), flags=re.I)
            num = self.phonebook.save(who, m.group("num"))
            if not num:
                raise ValueError(f"That doesn't look like a phone number: {m.group('num')!r}")
            mem = Memory(f"{who}'s number is +{num}", "phone")
        elif m := _ALIAS.match(body):
            a, b = m.group("a").strip().lower(), m.group("b").strip()
            items = [x for x in items if not (x.kind == "alias" and x.text.lower().startswith(a + " means "))]
            mem = Memory(f"{a} means {b}", "alias")
        elif m := _NAME.search(body):
            items = [x for x in items if x.kind != "name"]  # one name only
            mem = Memory(f"My name is {m.group('name').strip()}", "name")
        else:
            mem = Memory(body, "preference" if _PREF.search(body) else "fact")
        items.append(mem)
        self._write(items)
        return mem

    def name(self) -> str:
        for m in reversed(self.all()):
            if m.kind == "name":
                return m.text.removeprefix("My name is ").strip()
        return ""

    def aliases(self) -> dict[str, str]:
        out = {}
        for m in self.all():
            if m.kind == "alias" and " means " in m.text:
                a, b = m.text.split(" means ", 1)
                out[a.strip().lower()] = b.strip()
        return out

    def preferences(self) -> list[str]:
        return [m.text for m in self.all() if m.kind == "preference"]

    def search(self, query: str, k: int = 3, min_score: float = 0.3) -> list[tuple[Memory, float]]:
        items = self.all()
        if not items or self.embedder is None:
            return []
        idx = HybridIndex([(m.id, m.text) for m in items], self.embedder, semantic_weight=0.6)
        by_id = {m.id: m for m in items}
        return [(by_id[x.label], x.score) for x in idx.search(query, top_k=k) if x.score >= min_score]

    def forget(self, query: str) -> Memory | None:
        hits = self.search(strip_forget(query), k=1, min_score=0.45)
        if not hits:
            return None
        target = hits[0][0]
        self._write([m for m in self.all() if m.id != target.id])
        if target.kind == "phone" and self.phonebook is not None and self.phonebook.path.exists():
            data = self.phonebook.local()
            if data.pop(target.text.split("'s number is ")[0].lower(), None) is not None:
                self.phonebook.path.write_text(json.dumps(data, indent=2))
        if target.kind == "contact" and self.contacts_path.exists():
            data = json.loads(self.contacts_path.read_text())
            who = target.text.split("'s email is ")[0].lower()
            if data.pop(who, None) is not None:
                self.contacts_path.write_text(json.dumps(data, indent=2))
        return target


def strip_forget(text: str) -> str:
    return re.sub(r"^\s*(?:please\s+)?(?:forget|delete|remove)(?:\s+(?:that|the fact that|about))?\s+", "", text,
                  flags=re.IGNORECASE).strip(" .")
