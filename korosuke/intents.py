"""Intent catalog. Examples are what the hybrid index matches against.

Add phrasings here to teach new ways of saying things. No code changes needed.
status="planned" intents are recognised now so you can test understanding; their tools land in later steps.
"""
from typing import Literal

from pydantic import BaseModel


class Intent(BaseModel):
    name: str
    description: str
    status: Literal["ready", "planned"]
    step: int | None = None  # build step that delivers the tool
    examples: list[str]


CATALOG: list[Intent] = [
    Intent(
        name="open_app",
        description="Open or switch to a Mac app or a website",
        status="ready",
        examples=[
            "open safari", "launch outlook", "start spotify", "fire up chrome",
            "bring up the calculator app", "can you open notes", "go to gmail",
            "switch to slack", "open microsoft word", "pull up my browser", "open whatsapp", "open vs code",
            "open kiro", "open finder",
        ],
    ),
    Intent(
        name="open_dock_apps",
        description="Open all the apps pinned in the Dock (the bar at the bottom)",
        status="ready",
        examples=["open all apps in my dock", "open all apps present in the lower bar", "launch everything in my dock",
                  "start all my taskbar apps"],
    ),
    Intent(
        name="write_clipboard",
        description="Put what's on the clipboard into an app (code becomes a file in VS Code/Kiro)",
        status="ready",
        examples=["write this python code from the clipboard", "paste the clipboard into notes",
                  "put what I copied into the editor", "write the code I copied"],
    ),
    Intent(
        name="whatsapp_message",
        description="Send a WhatsApp message to someone (sent only after you say send)",
        status="ready",
        examples=["whatsapp mom saying I'll be late", "send dad a whatsapp message that dinner is ready",
                  "message mom on whatsapp", "text my sister on whatsapp saying happy birthday"],
    ),
    Intent(
        name="web_search",
        description="Search the web, YouTube, or ask Claude / ChatGPT (opens in your browser)",
        status="ready",
        examples=["search for best laptops 2026", "google weather in boston", "search youtube for lofi music",
                  "ask claude how do black holes work", "look up campus library hours", "ask chatgpt to write a poem"],
    ),
    Intent(
        name="find_files",
        description="Find files on this Mac and show them in Finder",
        status="ready",
        examples=["find my resume pdf", "where is my project report", "find files named budget",
                  "show me photos from goa", "locate the slides for my presentation"],
    ),
    Intent(
        name="calculate",
        description="Do arithmetic or a calculation",
        status="ready",
        examples=[
            "what is 25 times 4", "calculate 15 percent of 240", "how much is 1200 divided by 12",
            "add 45 and 78", "square root of 144", "what's 3 plus 5", "compute 2 to the power of 10",
            "do the math for 19 minus 7", "multiply 6 by 7",
        ],
    ),
    Intent(
        name="reply_email",
        description="Reply to the email currently on screen",
        status="ready",
        examples=[
            "reply to this email", "I want to reply to this email", "give the person a reply",
            "respond to this message", "write back to them", "answer this mail",
            "draft a response to this email", "send them a reply",
        ],
    ),
    Intent(
        name="summarize_unread_email",
        description="Read or summarise unread emails across all accounts, right now",
        status="ready",
        examples=[
            "summarize my unread emails", "read every unread email",
            "give me the summary of unread emails in all my gmail accounts",
            "what new mail do I have", "any unread messages in my inbox", "catch me up on my email",
            "read out my new emails",
        ],
    ),
    Intent(
        name="compose_email",
        description="Write a new email to someone (drafted, sent only after you say send)",
        status="ready",
        examples=[
            "write an email to john", "send a mail to my professor about the deadline",
            "draft an email", "compose a new message to sarah", "email my manager that I am running late",
        ],
    ),
    Intent(
        name="todays_meetings",
        description="List today's or tomorrow's meetings and calendar events",
        status="ready",
        examples=[
            "what meetings do I have today", "what's on my calendar", "show my schedule for today",
            "do I have any calls today", "what's on my schedule tomorrow", "am I free this afternoon",
        ],
    ),
    Intent(
        name="morning_brief",
        description="Set up a recurring routine, e.g. every morning summarise unread mail and today's meetings",
        status="ready",
        examples=[
            "every morning summarize unread mail and today's meetings", "set up a daily briefing",
            "each morning tell me my emails and calendar", "schedule a morning summary every day",
            "every day at 8 give me my inbox and meetings",
        ],
    ),
    Intent(
        name="run_brief",
        description="Give the daily brief right now (unread mail + today's meetings)",
        status="ready",
        examples=["give me my morning brief", "brief me", "what's my day look like", "catch me up on everything",
                  "run my daily briefing now"],
    ),
    Intent(
        name="remember",
        description="Remember a fact, preference, your name or someone's email",
        status="ready",
        examples=["remember that my professor's email is lee@school.edu", "remember I prefer short emails",
                  "note that my name is Sam", "don't forget my manager is Priya", "keep in mind I sign emails as Sam"],
    ),
    Intent(
        name="recall",
        description="Say what Korosuke remembers",
        status="ready",
        examples=["what do you remember", "what do you know about me", "what's my professor's email",
                  "do you remember my manager's name"],
    ),
    Intent(
        name="forget",
        description="Forget something Korosuke remembered",
        status="ready",
        examples=["forget that I prefer short emails", "forget my professor's email", "delete that memory"],
    ),
    Intent(
        name="read_screen",
        description="Read or summarise what is on the screen right now",
        status="ready",
        examples=[
            "what's on my screen", "read this page", "summarize what I'm looking at", "what does this say",
            "read this to me", "explain what's on the screen",
        ],
    ),
    Intent(
        name="help",
        description="Ask what the agent can do",
        status="ready",
        examples=["what can you do", "help", "show me your commands", "how do I use you"],
    ),
]

BY_NAME = {i.name: i for i in CATALOG}


def index_items() -> list[tuple[str, str]]:
    return [(i.name, ex) for i in CATALOG for ex in i.examples]
