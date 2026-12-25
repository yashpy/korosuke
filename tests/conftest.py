import pytest

from korosuke.embeddings import HashingEmbedder
from korosuke.hybrid import HybridIndex
from korosuke.intents import index_items
from korosuke.router import Router

FAKE_APPS = {"safari": "Safari", "calculator": "Calculator", "notes": "Notes", "spotify": "Spotify",
             "microsoft outlook": "Microsoft Outlook", "google chrome": "Google Chrome"}


class FakeLLM:
    """Returns queued answers; records calls."""

    def __init__(self, answers=None):
        self.answers = dict(answers or {})
        self.calls = []

    def structured(self, system, prompt, schema):
        self.calls.append((schema.__name__, prompt))
        data = self.answers.get(schema.__name__)
        return schema.model_validate(data) if data is not None else None


@pytest.fixture
def index():
    return HybridIndex(index_items(), HashingEmbedder(), semantic_weight=0.6)


@pytest.fixture
def make_router(index):
    def _make(llm=None, **kw):
        return Router(index, llm, dry_run=True, apps=dict(FAKE_APPS), **kw)
    return _make
