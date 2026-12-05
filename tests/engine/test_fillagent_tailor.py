import json

from openrecruiter.engine.fillagent import providers as providers_mod
from openrecruiter.engine.fillagent import tailor

ORIGINAL = "Built a dashboard used by the team to track weekly metrics."


def _fake(reply_text, cost=0.0005):
    def _complete(spec, system, user, *, max_tokens=300, cache_system=True):
        return providers_mod.CompletionResult(
            text=reply_text, input_tokens=100, output_tokens=20, cache_write_tokens=0,
            cache_read_tokens=0, cost_usd=cost, route_used="fake", latency_s=0.01)
    return _complete


def test_tailor_bullet_accepts_a_truthful_rewrite():
    reply = json.dumps({"rewrite": "Built a dashboard used by the team to monitor weekly metrics."})
    r = tailor.tailor_bullet(ORIGINAL, "We value monitoring and metrics.", model_key="haiku-5.5",
                              _complete=_fake(reply))
    assert r.changed and r.calls_used == 1
    assert r.final_text == "Built a dashboard used by the team to monitor weekly metrics."


def test_tailor_bullet_rejects_an_invented_claim_and_falls_back_to_original():
    calls = {"n": 0}

    def _complete(spec, system, user, *, max_tokens=300, cache_system=True):
        calls["n"] += 1
        return providers_mod.CompletionResult(
            text=json.dumps({"rewrite": "Built a dashboard used by 50 stakeholders."}),
            input_tokens=100, output_tokens=20, cache_write_tokens=0, cache_read_tokens=0,
            cost_usd=0.0005, route_used="fake", latency_s=0.01)

    r = tailor.tailor_bullet(ORIGINAL, "posting text", model_key="haiku-5.5", max_calls=2, _complete=_complete)
    assert calls["n"] == 2                 # one call, one repair attempt, both rejected
    assert r.final_text == ORIGINAL and not r.changed
    assert len(r.rejected_rewrites) == 2


def test_tailor_bullet_caps_at_max_calls():
    def _complete(spec, system, user, *, max_tokens=300, cache_system=True):
        return providers_mod.CompletionResult(
            text=json.dumps({"rewrite": "invents 999 new customers"}), input_tokens=10, output_tokens=5,
            cache_write_tokens=0, cache_read_tokens=0, cost_usd=0.0001, route_used="fake", latency_s=0.01)

    r = tailor.tailor_bullet(ORIGINAL, "posting", model_key="haiku-5.5", max_calls=2, _complete=_complete)
    assert r.calls_used == 2
