import pytest

from openrecruiter.engine.fillagent import providers as providers_mod


def test_cost_of_haiku_matches_hand_computed_dollars():
    spec = providers_mod.PRICING["haiku-5.5"]
    # 10,000 input + 2,000 cached-read + 500 cache-write + 300 output tokens
    cost = providers_mod.cost_of(spec, input_tokens=10_000, output_tokens=300,
                                  cache_write_tokens=500, cache_read_tokens=2_000)
    expected = (10_000 / 1e6) * 0.10 + (300 / 1e6) * 0.50 + (500 / 1e6) * 0.125 + (2_000 / 1e6) * 0.01
    assert abs(cost - expected) < 1e-12


def test_cost_of_handles_a_model_with_no_cache_pricing():
    spec = providers_mod.PRICING["gpt-5-mini"]
    cost = providers_mod.cost_of(spec, input_tokens=1000, output_tokens=200, cache_write_tokens=999)
    # gpt-5-mini has no price_cache_write_per_m -- it must be silently ignored, not raise
    expected = (1000 / 1e6) * 0.25 + (200 / 1e6) * 2.00
    assert abs(cost - expected) < 1e-12


def test_resolve_route_prefers_native_key_when_configured(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
    spec = providers_mod.PRICING["gemini-3.1-flash-lite"]
    assert providers_mod.resolve_route(spec) == "gemini"


def test_resolve_route_falls_back_to_openrouter_with_no_native_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    spec = providers_mod.PRICING["haiku-5.5"]
    assert providers_mod.resolve_route(spec) == "openrouter"


def test_complete_raises_no_api_key_when_openrouter_key_is_also_absent(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    spec = providers_mod.PRICING["haiku-5.5"]
    with pytest.raises(providers_mod.NoApiKey):
        providers_mod.complete(spec, "sys", "user")


def test_every_pricing_entry_has_a_source_and_verified_at():
    for key, spec in providers_mod.PRICING.items():
        assert spec.source, f"{key} missing a pricing source"
        assert spec.verified_at, f"{key} missing verified_at"
        assert spec.price_in_per_m > 0 and spec.price_out_per_m > 0
