"""Real-model paraphrase checks. Skipped when Ollama models are not installed."""
import pytest

from korosuke.agent import build_router
from korosuke.config import Settings
from korosuke.embeddings import ollama_has_model

S = Settings()
pytestmark = pytest.mark.skipif(
    not (ollama_has_model(S.ollama_url, S.embed_model) and ollama_has_model(S.ollama_url, S.llm_model)),
    reason="Ollama models not available",
)

CASES = [
    ("I want to reply this email", "reply_email"),
    ("give the person a reply", "reply_email"),
    ("shoot them a response", "reply_email"),
    ("read every unread emails", "summarize_unread_email"),
    ("give me the summary of unread emails I have in all my gmails", "summarize_unread_email"),
    ("what did I miss in my inbox", "summarize_unread_email"),
    ("every morning summarize the unread mail and todays meetings", "morning_brief"),
    ("each day at 9 brief me on mail and calendar", "morning_brief"),
    ("could you launch outlook for me", "open_app"),
    ("I wanna use spotify", "open_app"),
    ("whats 18 percent of 75", "calculate"),
    ("am I busy today", "todays_meetings"),
    ("what's on my agenda tomorrow", "todays_meetings"),
    ("how does my day look", "run_brief"),
    ("remember that my advisor's email is kim@school.edu", "remember"),
    ("what do you remember about me", "recall"),
    ("forget my advisor's email", "forget"),
    ("what am I looking at right now", "read_screen"),
    ("every weekday at 9 read me my new emails", "morning_brief"),
    ("can you respond to her", "reply_email"),
]


@pytest.fixture(scope="module")
def router(tmp_path_factory):
    return build_router(Settings(home=tmp_path_factory.mktemp("korosuke")), dry_run=True)


@pytest.mark.parametrize("text,intent", CASES)
def test_paraphrases(router, text, intent):
    assert router.classify(text).intent == intent


def test_rejects_out_of_scope(router):
    assert router.classify("tell me a joke about cats").intent == "unknown"
