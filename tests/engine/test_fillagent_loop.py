import json

from openrecruiter.engine.fillagent import providers as providers_mod
from openrecruiter.engine.fillagent import loop
from openrecruiter.engine.fillagent.schema import FormField

SPEC = providers_mod.PRICING["haiku-5.5"]
BANK = {"phone": "555-0100", "work_authorization": "US Citizen", "location_public": "Provo, UT"}
JOBS = ({"company": "Acme", "title": "PM", "date": "2021-2024"},)
JOB = {"company": "Widgetco", "title": "Senior PM", "location": "Remote", "posting_text": "Build widgets."}


def _fake_complete(reply_text, *, cost=0.001, in_tok=500, out_tok=100):
    def _complete(spec, system, user, *, max_tokens=1500, cache_system=True):
        return providers_mod.CompletionResult(
            text=reply_text, input_tokens=in_tok, output_tokens=out_tok,
            cache_write_tokens=0, cache_read_tokens=0, cost_usd=cost,
            route_used="fake", latency_s=0.01)
    return _complete


def test_fill_step_accepts_a_clean_free_text_answer():
    fields = [FormField(id=0, label="Why do you want this role?", kind="textarea")]
    reply = json.dumps([{"id": 0, "value": "I led a team of 12 engineers at Acme.", "support": [
        {"option": "I led a team of 12 engineers at Acme.", "quote": "Led a team of 12 engineers at Acme."}]}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", jobs_history=JOBS,
                             facts="Led a team of 12 engineers at Acme.",
                             _complete=_fake_complete(reply))
    assert result.turns == 1
    assert len(result.filled()) == 1
    assert result.outcomes[0].origin == "model"


def test_fill_step_parks_an_unsupported_claim():
    fields = [FormField(id=0, label="Why do you want this role?", kind="textarea")]
    reply = json.dumps([{"id": 0, "value": "I led a team of 500 engineers."}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", facts="Led 12 engineers.",
                             _complete=_fake_complete(reply))
    assert len(result.parked()) == 1
    assert "500" in result.outcomes[0].park_reason


def test_fill_step_substitutes_a_placeholder_for_a_hard_fact():
    fields = [FormField(id=0, label="Best way to reach you?", kind="text")]
    reply = json.dumps([{"id": 0, "value": "You can reach me at {phone}."}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[0].origin == "model"
    assert result.outcomes[0].value == "You can reach me at 555-0100."


def test_fill_step_parks_a_closed_option_the_model_invented():
    fields = [FormField(id=0, label="Willing to relocate?", kind="select", options=("Yes", "No"))]
    reply = json.dumps([{"id": 0, "value": "Maybe"}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[0].origin == "parked"
    assert "not one of the form's options" in result.outcomes[0].park_reason


def test_fill_step_parks_a_bare_salary_number():
    fields = [FormField(id=0, label="Desired salary?", kind="text")]
    reply = json.dumps([{"id": 0, "value": "$150,000"}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[0].origin == "parked"
    assert "salary" in result.outcomes[0].park_reason


def test_fill_step_honors_an_explicit_park():
    fields = [FormField(id=0, label="Are you a licensed attorney?", kind="select", options=("Yes", "No"))]
    reply = json.dumps([{"id": 0, "value": None, "park": "no record of a law license"}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[0].origin == "parked"
    assert result.outcomes[0].park_reason == "no record of a law license"


def test_fill_step_repairs_once_on_unparseable_reply_then_gives_up():
    fields = [FormField(id=0, label="Why this role?", kind="textarea")]
    calls = {"n": 0}

    def _complete(spec, system, user, *, max_tokens=1500, cache_system=True):
        calls["n"] += 1
        return providers_mod.CompletionResult(
            text="not json at all", input_tokens=10, output_tokens=5, cache_write_tokens=0,
            cache_read_tokens=0, cost_usd=0.0001, route_used="fake", latency_s=0.01)

    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_complete)
    assert calls["n"] == 2            # one call, one repair, then stop
    assert result.turns == 2
    assert result.outcomes[0].origin == "parked"


def test_fill_step_counts_tokens_and_cost_across_turns():
    fields = [FormField(id=0, label="Why this role?", kind="textarea")]
    reply = json.dumps([{"id": 0, "value": "I am excited about this role."}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5",
                             _complete=_fake_complete(reply, cost=0.0023, in_tok=800, out_tok=50))
    assert result.turns == 1
    assert result.input_tokens == 800 and result.output_tokens == 50
    assert abs(result.cost_usd - 0.0023) < 1e-9


def test_fill_step_blank_for_a_field_the_model_never_addressed():
    fields = [FormField(id=0, label="Q0", kind="text"), FormField(id=1, label="Q1", kind="text")]
    reply = json.dumps([{"id": 0, "value": "an answer with no claims"}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[1].origin == "blank"


def test_fill_step_enforces_context_budget_by_truncating_posting_text():
    fields = [FormField(id=0, label="Why this role?", kind="textarea")]
    job = dict(JOB, posting_text="x" * 200_000)   # forces the truncation branch
    reply = json.dumps([{"id": 0, "value": "an answer with no claims"}])
    result = loop.fill_step(job, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.context_tokens <= providers_mod.CONTEXT_BUDGET_TOKENS
    assert result.truncated


def test_fill_step_renders_a_boolean_answer_as_yes_no_not_python_bool_str():
    fields = [FormField(id=0, label="Willing to relocate?", kind="boolean", options=("Yes", "No"))]
    reply = json.dumps([{"id": 0, "value": False}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[0].value == "No"


def test_fill_step_parks_a_closed_kind_field_with_no_options_on_record():
    fields = [FormField(id=0, label="Willing to relocate?", kind="select", options=())]
    reply = json.dumps([{"id": 0, "value": "Yes"}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[0].origin == "parked"
    assert "no options on record" in result.outcomes[0].park_reason


def test_fill_step_accepts_ids_that_are_floats_or_numeric_strings():
    fields = [FormField(id=0, label="Why this role?", kind="textarea")]
    reply = json.dumps([{"id": 0.0, "value": "an answer with no claims"}])
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[0].origin == "model"


def test_fill_step_handles_a_bracket_inside_a_json_string_value():
    fields = [FormField(id=0, label="Why this role?", kind="textarea")]
    reply = '[{"id": 0, "value": "see the [attached] cover letter, no claims here"}]'
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", _complete=_fake_complete(reply))
    assert result.outcomes[0].origin == "model"


def test_fill_step_rejects_an_unknown_model_key_without_crashing():
    fields = [FormField(id=0, label="Why this role?", kind="textarea")]
    result = loop.fill_step(JOB, fields, BANK, model_key="not-a-real-model")
    assert result.outcomes[0].origin == "parked"
    assert "PRICING" in result.error


def test_fill_step_shrinks_facts_when_the_sheet_not_the_posting_is_oversized():
    fields = [FormField(id=0, label="Why this role?", kind="textarea")]
    reply = json.dumps([{"id": 0, "value": "an answer with no claims"}])
    huge_facts = "line of facts. " * 20_000     # ~300k chars, posting_text stays tiny
    result = loop.fill_step(JOB, fields, BANK, model_key="haiku-5.5", facts=huge_facts,
                             _complete=_fake_complete(reply))
    assert result.context_tokens <= providers_mod.CONTEXT_BUDGET_TOKENS
    assert any("facts text cut" in t for t in result.truncated)
