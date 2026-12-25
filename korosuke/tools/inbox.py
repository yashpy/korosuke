"""Unread mail across accounts: fetch (deterministic), summarise (local LLM, schema-validated)."""
from dataclasses import dataclass
from email.utils import parseaddr
from typing import Protocol

from pydantic import BaseModel, Field

from ..schemas import Result


@dataclass
class MailMessage:
    account: str
    id: str
    sender: str          # display name or address
    sender_address: str
    subject: str
    date: str
    snippet: str


class MailSource(Protocol):
    account: str

    def unread(self, limit: int) -> list[MailMessage]: ...


class GmailSource:
    def __init__(self, account: str, service):
        self.account, self.service = account, service  # service = googleapiclient build("gmail", "v1")

    @classmethod
    def from_accounts(cls, accounts, label: str):
        from googleapiclient.discovery import build

        return cls(label, build("gmail", "v1", credentials=accounts.creds(label), cache_discovery=False))

    def unread(self, limit: int = 20) -> list[MailMessage]:
        users = self.service.users()
        resp = users.messages().list(userId="me", q="is:unread in:inbox", maxResults=limit).execute()
        out = []
        for ref in resp.get("messages", []):
            m = users.messages().get(userId="me", id=ref["id"], format="metadata",
                                     metadataHeaders=["From", "Subject", "Date"]).execute()
            h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
            name, addr = parseaddr(h.get("from", ""))
            out.append(MailMessage(self.account, m["id"], name or addr or "unknown", addr,
                                   h.get("subject", "(no subject)"), h.get("date", ""), m.get("snippet", "")))
        return out


class _Item(BaseModel):
    index: int = Field(description="Number of the email in the list")
    gist: str = Field(description="One short sentence: what the sender wants or says")
    needs_reply: bool | None = Field(None, description="true if the user is asked something; null if unclear")
    urgent: bool | None = Field(None, description="true only if there is an explicit deadline or urgency; else null")


class InboxSummary(BaseModel):
    items: list[_Item]


SUMMARY_SYSTEM = (
    "Summarise each email in one short plain-English sentence for a busy person. Use only the given text; "
    "never invent details. Mark needs_reply/urgent only when the text clearly says so, otherwise null. "
    "Return one item per email, using its number as index."
)


class InboxService:
    def __init__(self, sources: list[MailSource], llm=None, limit_per_account: int = 15, setup_hint: str = ""):
        self.sources, self.llm, self.limit = sources, llm, limit_per_account
        self.setup_hint = setup_hint

    def fetch(self) -> tuple[list[MailMessage], list[str]]:
        msgs, errors = [], []
        for s in self.sources:
            try:
                msgs.extend(s.unread(self.limit))
            except Exception as e:  # one broken account must not hide the others
                errors.append(f"{s.account}: {type(e).__name__}: {str(e)[:120]}")
        return msgs, errors

    def summarise(self, msgs: list[MailMessage]) -> dict[int, _Item]:
        if not msgs or self.llm is None:
            return {}
        listing = "\n".join(f"{i}. From: {m.sender} | Subject: {m.subject} | Text: {m.snippet[:300]}"
                            for i, m in enumerate(msgs, 1))
        s = self.llm.structured(SUMMARY_SYSTEM, listing, InboxSummary)
        if s is None:
            return {}
        return {it.index: it for it in s.items if 1 <= it.index <= len(msgs)}

    def report(self) -> Result:
        if not self.sources:
            return Result(ok=False, message="No mail accounts connected yet. " + self.setup_hint,
                          data={"speak": "No mail accounts are connected yet."})
        msgs, errors = self.fetch()
        per = {s.account: 0 for s in self.sources if not isinstance(s, AppleMailSource)}
        for m in msgs:
            per[m.account] = per.get(m.account, 0) + 1
        err = ("\nCouldn't read: " + "; ".join(errors)) if errors else ""
        if not msgs:
            return Result(ok=not errors, message="Inbox zero: no unread emails." + err,
                          data={"speak": "You have no unread emails.", "count": 0})
        gists = self.summarise(msgs)
        head = f"{len(msgs)} unread across {len(per)} account(s): " + ", ".join(f"{a} {n}" for a, n in per.items())
        lines = []
        for i, m in enumerate(msgs, 1):
            g = gists.get(i)
            asks = (g is not None and g.needs_reply) or "?" in m.snippet  # a direct question = needs reply
            flags = "".join([" ⚠️ urgent" if g and g.urgent else "", " ↩︎ needs reply" if asks else ""])
            lines.append(f"{i}. [{m.account}] {m.sender} — {m.subject}" + (f"\n   {g.gist}" if g else "") + flags)
        top = [f"{m.sender}: {gists[i].gist if i in gists else m.subject}" for i, m in enumerate(msgs[:3], 1)]
        speak = f"You have {len(msgs)} unread emails. " + " ".join(f"{t}." for t in top)
        return Result(ok=True, message=head + "\n" + "\n".join(lines) + err,
                      data={"speak": speak, "count": len(msgs), "per_account": per, "errors": errors})


_FS, _RS = "\x1f", "\x1e"  # field / record separators (never appear in normal email text)


def apple_mail_script(limit: int) -> str:
    return f'''tell application "Mail"
  if (count of accounts) is 0 then error "Mail.app has no accounts"
  set out to ""
  set msgs to (messages of inbox whose read status is false)
  set n to count of msgs
  if n > {int(limit)} then set n to {int(limit)}
  repeat with i from 1 to n
    set m to item i of msgs
    set c to ""
    try
      set c to content of m
      if (length of c) > 400 then set c to text 1 thru 400 of c
    end try
    set acct to "Mail"
    try
      set acct to name of account of mailbox of m
    end try
    set out to out & acct & (character id 31) & (sender of m) & (character id 31) & (subject of m) & (character id 31) & (id of m) & (character id 31) & c & (character id 30)
  end repeat
  return out
end tell'''


class AppleMailSource:
    """Unread mail from every account added to Mail.app (Gmail, Outlook, iCloud, school…). No Google Cloud setup."""

    account = "Mail.app"

    def __init__(self, runner=None):
        from .email import run_osascript

        self.runner = runner or run_osascript

    def unread(self, limit: int = 20) -> list[MailMessage]:
        ok, out = self.runner(apple_mail_script(limit))
        if not ok:
            raise RuntimeError(out[:200])
        msgs = []
        for rec in filter(None, out.split(_RS)):
            f = (rec.split(_FS) + [""] * 5)[:5]
            name, addr = parseaddr(f[1])
            msgs.append(MailMessage(f[0].strip() or "Mail", f[3].strip(), name or addr or "unknown", addr,
                                    f[2].strip() or "(no subject)", "", " ".join(f[4].split())))
        return msgs
