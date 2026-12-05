"""The one place a form-fill call leaves this machine. Provider-neutral on purpose: req 7 bars routing
every call through one company's subscription (that is what the old Railgun cook did -- $2.90 a submit,
all on a Claude plan, which req 7(b) ("zero calls on any subscription login") now forbids), and the go-live
gate is won or lost on whether a model far cheaper than that subscription's can fill a form as well.

Four routes, chosen by what the caller passes and what keys are configured, never by a user-facing picker
(PRD 3.2.2 -- "the user never picks a model"):

  anthropic   api.anthropic.com/v1/messages, native prompt caching (cache_control, 5-minute TTL by default)
  openai      api.openai.com/v1/chat/completions, caching is automatic (no explicit TTL control, so
              `price_cache_write_per_m` is None and a cache "write" is never billed separately)
  gemini      generativelanguage.googleapis.com, explicit context caching is a SEPARATE API (CachedContent)
              this module does not call -- see PRICING's note on that model
  openrouter  openrouter.ai/api/v1/chat/completions, the ONLY route to a model whose own first-party API
              key this estate does not hold (no raw ANTHROPIC_API_KEY or OPENAI_API_KEY exists here --
              checked 2026-12-05, both `agents.vault` and every known .env). PRD 3.3 allows OpenRouter for
              PII ONLY with `provider.zdr: true` and `provider.data_collection: "deny"` on every request
              (verified against OpenRouter's own docs 2026-12-05: those are the literal field names,
              nested under "provider"), so complete() sets both unconditionally for this route -- never
              optional, never a caller-supplied flag.

Every price in PRICING was read from the provider's own pricing page on 2026-12-05 (not estimated, not
carried over from an older model), and cross-checked against OpenRouter's live /api/v1/models response the
same day, which matched to the dollar on every model that has both a first-party and an OpenRouter listing
-- evidence OpenRouter passes first-party price through unmarked-up for these four models, not that its
number is independently authoritative. There is no live price-check call here (one would add a network
round trip, and a cost model, before the first real one): re-verify PRICING before trusting it more than a
few months out.
"""
from __future__ import annotations

import dataclasses
import json
import os
import time
import urllib.error
import urllib.request
from typing import Optional

USER_AGENT = "openrecruiter-fillagent/0.1 (+https://github.com/jddavenportOpen/open-recruiter)"
DEFAULT_TIMEOUT = 60.0
#: PRD 6 lane A acceptance test: "context per step 35k or less." Enforced in loop.py on the rendered
#: prompt before it is sent, not just counted after the fact.
CONTEXT_BUDGET_TOKENS = 35_000


class ProviderError(RuntimeError):
    """The call did not produce a usable completion: network fault, non-2xx, or a reply with no text."""


class NoApiKey(ProviderError):
    """This route's env var is unset. Distinct from ProviderError so a bake-off can skip a model with one
    line in its report instead of a traceback (brief A.2: "if a provider key is missing, say so and
    continue with the rest")."""


@dataclasses.dataclass(frozen=True)
class ModelSpec:
    """One priced, callable model. `key` is the bake-off's stable id for it; `route` picks the branch in
    complete(); `api_model` is the id that route's API expects (NOT always equal to `key` -- OpenRouter
    prefixes with the vendor and spells Anthropic ids with a dot, e.g. "anthropic/claude-haiku-5.5")."""
    key: str
    route: str                      # "anthropic" | "openai" | "gemini"
    api_model: str
    openrouter_model: str            # the id OpenRouter lists this exact model under
    price_in_per_m: float            # $ / 1,000,000 input tokens, base (uncached) rate
    price_out_per_m: float           # $ / 1,000,000 output tokens
    price_cache_write_per_m: Optional[float] = None   # $ / 1M tokens written to cache (None: no write charge)
    price_cache_read_per_m: Optional[float] = None    # $ / 1M tokens read from cache (None: caching unsupported)
    cache_ttl_s: Optional[int] = None                 # None: no explicit TTL (automatic, or uncached)
    source: str = ""
    verified_at: str = ""


#: PRD 6 lane A candidates, verbatim: "Haiku 5.5, Sonnet 5.5, a GPT mini tier, Gemini Flash paid."
#: Sonnet 5.5 is the escalation rung (PRD 3.2.5) and the quality ceiling the cheap models are measured
#: against here, not itself a go-live candidate for form fill (its $/application already fails req 7).
PRICING: dict[str, ModelSpec] = {
    "haiku-5.5": ModelSpec(
        key="haiku-5.5", route="anthropic", api_model="claude-haiku-5-5",
        openrouter_model="anthropic/claude-haiku-5.5",
        price_in_per_m=0.10, price_out_per_m=0.50,
        price_cache_write_per_m=0.125, price_cache_read_per_m=0.01, cache_ttl_s=300,
        source="https://platform.claude.com/docs/en/about-claude/pricing (prompts <=100k tokens tier)",
        verified_at="2026-12-05"),
    "sonnet-5.5": ModelSpec(
        key="sonnet-5.5", route="anthropic", api_model="claude-sonnet-5-5",
        openrouter_model="anthropic/claude-sonnet-5.5",
        price_in_per_m=2.00, price_out_per_m=10.00,
        price_cache_write_per_m=2.50, price_cache_read_per_m=0.10, cache_ttl_s=300,
        source="https://platform.claude.com/docs/en/about-claude/pricing",
        verified_at="2026-12-05"),
    "gpt-5-mini": ModelSpec(
        key="gpt-5-mini", route="openai", api_model="gpt-5-mini",
        openrouter_model="openai/gpt-5-mini",
        price_in_per_m=0.25, price_out_per_m=2.00,
        price_cache_write_per_m=None, price_cache_read_per_m=0.025, cache_ttl_s=None,
        source="https://developers.openai.com/api/docs/pricing (automatic prompt caching, no write charge)",
        verified_at="2026-12-05"),
    "gemini-3.1-flash-lite": ModelSpec(
        key="gemini-3.1-flash-lite", route="gemini", api_model="gemini-3.1-flash-lite",
        openrouter_model="google/gemini-3.1-flash-lite",
        price_in_per_m=0.25, price_out_per_m=1.50,
        price_cache_write_per_m=None, price_cache_read_per_m=0.025, cache_ttl_s=None,
        source="https://aistudio.google.com/docs/pricing (paid tier; explicit context caching needs the "
               "separate CachedContent API this module does not call, so no call here is billed a cache "
               "rate -- price_cache_write_per_m is None for that reason, not because caching is free)",
        verified_at="2026-12-05"),
}

_NATIVE_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


def has_native_key(route: str) -> bool:
    return bool(os.environ.get(_NATIVE_KEY_ENV.get(route, ""), "").strip())


def resolve_route(spec: ModelSpec) -> str:
    """"anthropic"/"openai"/"gemini" when that route's own key is configured, else "openrouter" (this
    estate's actual situation for every Anthropic and OpenAI model, 2026-12-05: checked, no native key for
    either). Never silently prefers OpenRouter over a configured native key -- native is cheaper when both
    exist, since OpenRouter adds a second hop at identical first-party pricing and no benefit."""
    if spec.route in _NATIVE_KEY_ENV and has_native_key(spec.route):
        return spec.route
    return "openrouter"


@dataclasses.dataclass
class CompletionResult:
    text: str
    input_tokens: int
    output_tokens: int
    cache_write_tokens: int
    cache_read_tokens: int
    cost_usd: float
    route_used: str
    latency_s: float
    raw: dict = dataclasses.field(default_factory=dict, repr=False)


def cost_of(spec: ModelSpec, *, input_tokens: int, output_tokens: int,
            cache_write_tokens: int = 0, cache_read_tokens: int = 0) -> float:
    c = (input_tokens / 1e6) * spec.price_in_per_m + (output_tokens / 1e6) * spec.price_out_per_m
    if cache_write_tokens and spec.price_cache_write_per_m:
        c += (cache_write_tokens / 1e6) * spec.price_cache_write_per_m
    if cache_read_tokens and spec.price_cache_read_per_m:
        c += (cache_read_tokens / 1e6) * spec.price_cache_read_per_m
    return c


def _post_json(url: str, headers: dict, body: dict, *, timeout: float = DEFAULT_TIMEOUT) -> dict:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                  headers={**headers, "Content-Type": "application/json",
                                           "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except ValueError as e:
            raise ProviderError(f"non-JSON 200 from {url.split('?')[0]}: {raw[:300]!r}") from e
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:800]
        raise ProviderError(f"HTTP {e.code} from {url.split('?')[0]}: {detail}") from e
    except urllib.error.URLError as e:
        raise ProviderError(f"network fault calling {url.split('?')[0]}: {e}") from e


def _call_anthropic(spec: ModelSpec, system: str, user: str, *, max_tokens: int,
                     cache_system: bool) -> CompletionResult:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise NoApiKey("ANTHROPIC_API_KEY is not set")
    sys_block = [{"type": "text", "text": system}]
    if cache_system:
        sys_block[0]["cache_control"] = {"type": "ephemeral"}   # default ttl is 5 minutes
    body = {"model": spec.api_model, "max_tokens": max_tokens, "system": sys_block,
            "messages": [{"role": "user", "content": user}]}
    t0 = time.monotonic()
    out = _post_json("https://api.anthropic.com/v1/messages",
                      {"x-api-key": key, "anthropic-version": "2023-06-01"}, body)
    text = "".join(b.get("text", "") for b in out.get("content") or [] if b.get("type") == "text")
    u = out.get("usage") or {}
    return CompletionResult(
        text=text, input_tokens=int(u.get("input_tokens") or 0), output_tokens=int(u.get("output_tokens") or 0),
        cache_write_tokens=int(u.get("cache_creation_input_tokens") or 0),
        cache_read_tokens=int(u.get("cache_read_input_tokens") or 0),
        cost_usd=cost_of(spec, input_tokens=int(u.get("input_tokens") or 0),
                          output_tokens=int(u.get("output_tokens") or 0),
                          cache_write_tokens=int(u.get("cache_creation_input_tokens") or 0),
                          cache_read_tokens=int(u.get("cache_read_input_tokens") or 0)),
        route_used="anthropic", latency_s=time.monotonic() - t0, raw=out)


def _call_openai(spec: ModelSpec, system: str, user: str, *, max_tokens: int) -> CompletionResult:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise NoApiKey("OPENAI_API_KEY is not set")
    body = {"model": spec.api_model, "max_completion_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    t0 = time.monotonic()
    out = _post_json("https://api.openai.com/v1/chat/completions", {"Authorization": f"Bearer {key}"}, body)
    text = ((out.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    u = out.get("usage") or {}
    cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    input_tok = max(int(u.get("prompt_tokens") or 0) - cached, 0)
    return CompletionResult(
        text=text, input_tokens=input_tok, output_tokens=int(u.get("completion_tokens") or 0),
        cache_write_tokens=0, cache_read_tokens=cached,
        cost_usd=cost_of(spec, input_tokens=input_tok, output_tokens=int(u.get("completion_tokens") or 0),
                          cache_read_tokens=cached),
        route_used="openai", latency_s=time.monotonic() - t0, raw=out)


def _call_gemini(spec: ModelSpec, system: str, user: str, *, max_tokens: int) -> CompletionResult:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise NoApiKey("GEMINI_API_KEY is not set")
    body = {"system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"maxOutputTokens": max_tokens}}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{spec.api_model}:generateContent?key={key}"
    t0 = time.monotonic()
    out = _post_json(url, {}, body)
    cands = out.get("candidates") or []
    parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
    text = "".join(p.get("text", "") for p in parts)
    if not text:
        finish = cands[0].get("finishReason") if cands else out.get("promptFeedback", {}).get("blockReason")
        if finish and finish != "STOP":
            raise ProviderError(f"Gemini returned no text, finishReason={finish!r} "
                                 f"(a safety/recitation/length block, not a parse failure)")
    u = out.get("usageMetadata") or {}
    return CompletionResult(
        text=text, input_tokens=int(u.get("promptTokenCount") or 0),
        output_tokens=int(u.get("candidatesTokenCount") or 0), cache_write_tokens=0, cache_read_tokens=0,
        cost_usd=cost_of(spec, input_tokens=int(u.get("promptTokenCount") or 0),
                          output_tokens=int(u.get("candidatesTokenCount") or 0)),
        route_used="gemini", latency_s=time.monotonic() - t0, raw=out)


def _call_openrouter(spec: ModelSpec, system: str, user: str, *, max_tokens: int) -> CompletionResult:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise NoApiKey("OPENROUTER_API_KEY is not set")
    body = {"model": spec.openrouter_model, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            # PRD 3.3: PII may only reach OpenRouter with BOTH set. Not optional on this route, and not a
            # caller-supplied flag -- every openrouter call gets it, unconditionally.
            "provider": {"zdr": True, "data_collection": "deny"}}
    t0 = time.monotonic()
    out = _post_json("https://openrouter.ai/api/v1/chat/completions",
                      {"Authorization": f"Bearer {key}",
                       "HTTP-Referer": "https://github.com/jddavenportOpen/open-recruiter",
                       "X-Title": "open-recruiter fill-agent bake-off"}, body)
    if out.get("error"):
        raise ProviderError(f"OpenRouter error for {body['model']}: {out['error']}")
    text = ((out.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    u = out.get("usage") or {}
    cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    # OpenRouter's documented usage schema has no cache-WRITE field as of 2026-12-05; read one
    # defensively in case a future response includes it, rather than hardcoding 0 and silently
    # undercounting an Anthropic cache-write charge on the only route this estate has to Claude today.
    cache_write = int(u.get("cache_creation_input_tokens") or (u.get("prompt_tokens_details") or {}).get(
        "cache_write_tokens") or 0)
    input_tok = max(int(u.get("prompt_tokens") or 0) - cached - cache_write, 0)
    return CompletionResult(
        text=text, input_tokens=input_tok, output_tokens=int(u.get("completion_tokens") or 0),
        cache_write_tokens=cache_write, cache_read_tokens=cached,
        cost_usd=cost_of(spec, input_tokens=input_tok, output_tokens=int(u.get("completion_tokens") or 0),
                          cache_write_tokens=cache_write, cache_read_tokens=cached),
        route_used="openrouter", latency_s=time.monotonic() - t0, raw=out)


def complete(spec: ModelSpec, system: str, user: str, *, max_tokens: int = 2000,
             cache_system: bool = True) -> CompletionResult:
    """ONE call. Routes to the cheapest path that can legally carry this request (resolve_route), never to
    a subscription login (req 7b -- there is no such branch in this module at all)."""
    route = resolve_route(spec)
    if route == "openrouter":
        return _call_openrouter(spec, system, user, max_tokens=max_tokens)
    if route == "anthropic":
        return _call_anthropic(spec, system, user, max_tokens=max_tokens, cache_system=cache_system)
    if route == "openai":
        return _call_openai(spec, system, user, max_tokens=max_tokens)
    if route == "gemini":
        return _call_gemini(spec, system, user, max_tokens=max_tokens)
    raise ProviderError(f"no such route {route!r}")
