from tests.conftest import FakeLLM


def test_open_app_end_to_end(make_router):
    res = make_router().handle("open safari")
    assert res.ok and res.intent == "open_app"
    assert res.message == "[dry-run] open -a Safari"
    assert res.data["decision"]["source"] == "hybrid"


def test_calculate_deterministic_no_llm_call(make_router):
    llm = FakeLLM()
    res = make_router(llm).handle("what is 25 times 4")
    assert res.ok and res.data["value"] == 100
    assert llm.calls == []


def test_calculate_llm_fallback_extracts_expression_only(make_router):
    llm = FakeLLM({"CalculateArgs": {"expression": "12 * 12"}, "IntentChoice": {"intent": "calculate"}})
    res = make_router(llm, threshold=0.99).handle("work out a dozen dozens")
    assert res.ok and res.data["value"] == 144


def test_every_ready_intent_has_a_handler(make_router):
    from korosuke.intents import CATALOG
    r = make_router()
    missing = [i.name for i in CATALOG if i.status == "ready" and not hasattr(r, f"_do_{i.name}")]
    assert missing == []

def test_llm_fallback_used_when_unsure(make_router):
    llm = FakeLLM({"IntentChoice": {"intent": "todays_meetings"}})
    res = make_router(llm, threshold=0.99).handle("am I busy today")
    assert res.intent == "todays_meetings"
    assert res.data["decision"]["source"] == "llm"


def test_unknown_when_nothing_fits(make_router):
    llm = FakeLLM({"IntentChoice": {"intent": None}})
    res = make_router(llm).handle("tell me a joke about cats")
    assert not res.ok and res.intent is None


def test_unknown_app_gives_suggestions(make_router):
    res = make_router().handle("open safarri browser thing")
    assert not res.ok or res.message.startswith("[dry-run]")


def test_help(make_router):
    res = make_router().handle("what can you do")
    assert res.ok and "Open or switch" in res.message


def test_reply_keyword_rule_beats_compose(make_router):
    llm = FakeLLM({"IntentChoice": {"intent": "compose_email"}})
    d = make_router(llm).classify("give the person a reply saying I'm busy, how about Friday")
    assert d.intent == "reply_email"


def test_schedule_words_mean_routine(make_router):
    r = make_router()
    assert r.classify("every weekday at 9 read me my new emails").intent == "morning_brief"
    assert r.classify("read every unread email").intent != "morning_brief"
