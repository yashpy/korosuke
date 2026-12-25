"""Today's / tomorrow's events from macOS Calendar (EventKit: every account added to Calendar.app)
and Google Calendar (same sign-in as Gmail). Deterministic merge, dedupe and wording."""
import datetime as dt
import re
import threading
from dataclasses import dataclass
from typing import Protocol

from ..schemas import Result


@dataclass(frozen=True)
class Event:
    source: str
    title: str
    start: dt.datetime
    end: dt.datetime
    all_day: bool = False
    location: str = ""


class CalendarSource(Protocol):
    name: str

    def events(self, start: dt.datetime, end: dt.datetime) -> list[Event]: ...


def day_window(text: str, now: dt.datetime | None = None) -> tuple[str, dt.datetime, dt.datetime]:
    now = now or dt.datetime.now()
    offset, label = (1, "tomorrow") if re.search(r"\btomorrow\b", text, re.I) else (0, "today")
    start = dt.datetime.combine(now.date() + dt.timedelta(days=offset), dt.time.min)
    return label, start, start + dt.timedelta(days=1)


class EventKitSource:
    name = "Calendar"

    def __init__(self):
        import EventKit

        self.ek = EventKit
        self.store = EventKit.EKEventStore.alloc().init()
        self._granted: bool | None = None

    def _access(self) -> bool:
        if self._granted is not None:
            return self._granted
        done, result = threading.Event(), {"ok": False}

        def cb(granted, err):
            result["ok"] = bool(granted)
            done.set()

        if hasattr(self.store, "requestFullAccessToEventsWithCompletion_"):  # macOS 14+
            self.store.requestFullAccessToEventsWithCompletion_(cb)
        else:
            self.store.requestAccessToEntityType_completion_(self.ek.EKEntityTypeEvent, cb)
        done.wait(60)
        self._granted = result["ok"]
        return self._granted

    def events(self, start, end):
        from Foundation import NSDate

        if not self._access():
            raise PermissionError("Calendar access denied: System Settings → Privacy & Security → Calendars.")
        pred = self.store.predicateForEventsWithStartDate_endDate_calendars_(
            NSDate.dateWithTimeIntervalSince1970_(start.timestamp()),
            NSDate.dateWithTimeIntervalSince1970_(end.timestamp()), None)
        out = []
        for e in self.store.eventsMatchingPredicate_(pred) or []:
            s = dt.datetime.fromtimestamp(e.startDate().timeIntervalSince1970())
            f = dt.datetime.fromtimestamp(e.endDate().timeIntervalSince1970())
            out.append(Event(str(e.calendar().title() or self.name), str(e.title() or "(no title)"), s, f,
                             bool(e.isAllDay()), str(e.location() or "")))
        return out


class GoogleCalendarSource:
    def __init__(self, name: str, service):
        self.name, self.service = name, service

    @classmethod
    def from_accounts(cls, accounts, label: str):
        from googleapiclient.discovery import build

        return cls(f"Google:{label}", build("calendar", "v3", credentials=accounts.creds(label), cache_discovery=False))

    def events(self, start, end):
        tz = dt.datetime.now().astimezone().tzinfo
        resp = self.service.events().list(
            calendarId="primary", timeMin=start.replace(tzinfo=tz).isoformat(),
            timeMax=end.replace(tzinfo=tz).isoformat(), singleEvents=True, orderBy="startTime").execute()
        out = []
        for e in resp.get("items", []):
            s, f = e.get("start", {}), e.get("end", {})
            if "date" in s:
                sd = dt.datetime.fromisoformat(s["date"])
                out.append(Event(self.name, e.get("summary", "(no title)"), sd, sd + dt.timedelta(days=1), True,
                                 e.get("location", "")))
            else:
                sd = dt.datetime.fromisoformat(s["dateTime"]).astimezone().replace(tzinfo=None)
                fd = dt.datetime.fromisoformat(f["dateTime"]).astimezone().replace(tzinfo=None)
                out.append(Event(self.name, e.get("summary", "(no title)"), sd, fd, False, e.get("location", "")))
        return out


def fmt_time(t: dt.datetime) -> str:
    return t.strftime("%-I:%M %p").replace(":00 ", " ")


class CalendarService:
    def __init__(self, sources: list[CalendarSource]):
        self.sources = sources

    def collect(self, start, end) -> tuple[list[Event], list[str]]:
        events, errors = [], []
        for s in self.sources:
            try:
                events += s.events(start, end)
            except Exception as e:
                errors.append(f"{s.name}: {str(e)[:120]}")
        seen, uniq = set(), []
        for e in sorted(events, key=lambda x: (not x.all_day, x.start)):
            key = (e.title.strip().lower(), e.start.replace(second=0, microsecond=0), e.all_day)
            if key not in seen:  # same event synced into two calendars
                seen.add(key)
                uniq.append(e)
        return uniq, errors

    def report(self, text: str = "", now: dt.datetime | None = None) -> Result:
        if not self.sources:
            return Result(ok=False, message="No calendars connected.")
        label, start, end = day_window(text, now)
        events, errors = self.collect(start, end)
        err = ("\nCouldn't read: " + "; ".join(errors)) if errors else ""
        if not events:
            return Result(ok=not errors or bool(self.sources[len(errors):]),
                          message=f"Nothing on your calendar {label}." + err,
                          data={"speak": f"You have nothing on your calendar {label}.", "count": 0})
        now = now or dt.datetime.now()
        lines = []
        for e in events:
            when = "all day" if e.all_day else f"{fmt_time(e.start)}–{fmt_time(e.end)}"
            done = " (done)" if (not e.all_day and label == "today" and e.end < now) else ""
            lines.append(f"• {when}  {e.title}" + (f" @ {e.location}" if e.location else "") + done)
        timed = [e for e in events if not e.all_day and (label != "today" or e.end >= now)]
        nxt = f" Next: {timed[0].title} at {fmt_time(timed[0].start)}." if timed else ""
        speak = f"You have {len(events)} event{'s' if len(events) != 1 else ''} {label}.{nxt}"
        return Result(ok=True, message=f"{label.capitalize()}: {len(events)} event(s)\n" + "\n".join(lines) + err,
                      data={"speak": speak, "count": len(events)})
