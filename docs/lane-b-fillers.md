# Lane B — deterministic code fillers (Greenhouse, Ashby)

## What shipped

- `openrecruiter/fillers/schema.py` — ATS-neutral `Question`/`FieldSpec`/`FillStats`,
  shared bank-matching (`match_option`) and EEO-safety (`is_eeo_label`, `is_decline_option`)
  rules used by both fillers.
- `openrecruiter/fillers/greenhouse.py` — fetches the real question schema off the
  **public** Job Board API (`?questions=true`) and builds an `apply.ApplyPacket`. Hands
  off to the EXISTING `apply.preflight`/`apply.submit` unmodified — no new submit path.
- `openrecruiter/fillers/ashby.py` — Ashby's public API carries no question schema and
  its apply page is an empty `<div id="root">` until a browser runs its JS (verified live,
  2026-12-05). This filler renders the page (a duck-typed `page`, e.g. the browser hub —
  no new runtime dependency), extracts the schema from the real DOM, fills it, screenshots,
  and **never submits** (there is no form POST to submit to — Ashby's real submit is a
  GraphQL mutation this lane was told not to build).
- `openrecruiter/fillers/railgun_adapter.py` — the import surface Railgun would use,
  gated by `OPENRECRUITER_CODE_FILLER_ENABLED=1` (default off, set nowhere in this repo).
- 56 new unit tests (`tests/test_fillers_greenhouse.py`, `tests/test_fillers_ashby.py`,
  `tests/test_railgun_adapter.py`), all against REAL captured fixtures
  (`tests/fixtures/greenhouse/stripe_8138044.json` — a live Job Board API response;
  `tests/fixtures/ashby/ashby_eng_manager_eu.json` — the literal output of `ashby.EXTRACT_JS`
  run against a live posting). Full suite: 694/694 passing, no regressions.

## Does this extend `apply.py`? No — by ATS, for two different reasons

- **Greenhouse: composes with it, unmodified.** Its hosted apply page is server-rendered
  HTML; `apply.py`'s `preflight`/`submit` already read and verify it correctly (92.7%
  finish, per the PRD's JD-only numbers) and own every hard-won failure mode (iframe
  confirmations, CSRF-carried hidden fields, redirect-chain SSRF). Forking that to save
  one import would duplicate every protection with nothing new to show for it. The
  schema API buys additive precision only: the authoritative field name to POST to, and
  real select option values — not a second verifier.
- **Ashby: cannot reach it at all.** Confirmed live: a plain GET of the apply page
  returns zero `<input>`/`<form>` elements, and submission is a GraphQL mutation, not a
  form POST. `apply.py`'s HTTP machinery has nothing to call here regardless of whether
  this lane had a schema.

## Acceptance evidence, honestly reported

`scripts/dry_run_greenhouse_50.py` fetches schemas for 46 REAL, live Greenhouse postings
(10 companies, read-only GETs, nothing submitted) and builds packets with one
GENERIC fact bank (not tuned per posting). Results:
`docs/dry-run-greenhouse-50-results-2026-12-05.json`.

- **Mean required-field fill rate: 58.1%. Postings at or above 90%: 2/46 (4.3%).**
  This is below the brief's 90% bar, and that is the honest number — not a tuning miss.
- **The mechanism is correct and verified at the unit level**: every select/multi-select
  question resolves to the right native option VALUE whenever the bank's answer text
  matches an option (unit-tested against the real Stripe schema, including the "US" vs
  "United States" abbreviation case, which correctly refuses to guess rather than
  mismatching). Identity fields (name/email/phone), hidden geocode fields, and the
  file-vs-text resume alternative are all handled correctly.
  - For evidence that the GAP is bank-content-depth, not a filler-code defect: a
    single "nice" posting (`stripe:8138044`) hits **86% required-field fill** with just
    13 generic bank entries; the worst performers (`brex`, `coinbase`, `airbnb`) carry
    REQUIRED questions that literally name the employer ("Have you previously worked at
    Brex?", "...or a company acquired by Capital One?") or are genuine essays ("Why have
    you chosen to apply to Airbnb?") or attestations ("Candidate AI Usage Attestation").
    No generic alias list can match an employer's own name, and the hard rule in the
    common brief forbids fabricating an attestation answer even if it could.
- **Closing this gap is NOT more filler code — it is a broader per-user fact bank**
  (Lane D's "intake and per-user fact bank" scope) and/or routing the genuinely-novel
  remainder through the `model` callback this lane already built and unit-tests (see
  `test_model_callback_is_used_only_after_the_bank_has_nothing`). Wiring a live model
  into this dry run was out of scope for this pass (no LLM calls were made against real
  postings) — the hook is proven correct in isolation, not demonstrated end-to-end here.
- **A real correctness fix came out of running this against real postings**: Airbnb puts
  its "Gender" EEO question in the ordinary `questions` array, not Greenhouse's separate
  `demographic_questions` key. Structural-key-only sensitivity detection would have missed
  it. Both fillers now also match on the question LABEL (`schema.is_eeo_label`), so a
  self-ID question is declined/deferred regardless of which bucket an employer put it in.

## Known limitations (documented, not silently shipped)

- **A true multi-select with more than one needed answer picks at most one option.**
  `match_option` returns a single (label, value); a question legitimately needing two+
  checked boxes under-fills rather than guessing which combination is right. Safe
  default (declines to the single clearest match, usually the EEO "decline" option,
  or falls to NEEDS_HUMAN), but not complete. Widening `ApplyPacket`/`wire()` to accept
  a list value (Greenhouse would need `urlencode(..., doseq=True)`) is a small, separate
  change to `apply.py` that this lane deliberately did NOT make — a flat `dict[str,str]`
  wire format is depended on by the submit path's own `deferred()`/`preflight()` logic,
  and that is outside a "Lane B: fillers" blast radius. Flagged for whoever owns
  `apply.py` next.
- **Ashby DOM extraction is a best-effort browser-automation reality, not a stable
  public contract.** It depends on Ashby's current CSS class names
  (`ashby-application-form-field-entry`, `ashby-application-form-question-title`, the
  `_required_` substring). A redesign breaks it; it will fail LOUD (empty/partial
  schema reported in stats, never a silent wrong fill) because nothing here guesses past
  a missing selector.


## Independent xhigh review, before merge

An independent `/code-review xhigh` pass (required by the common brief: this touches
truthfulness and EEO handling) found and this patch fixed, all before merge:

1. **Greenhouse + Ashby**: a sensitive/EEO question with a CONFIRMED bank answer that
   matched no option on the real form silently fell through to the decline option,
   discarding a real answer with no trace. Now defers to a human instead.
2. **`_merge_banks`**: a caller's own bank entry for "Email"/"Name" collided with the
   auto-generated identity-bank entry, making `answer_for` see two exact matches and
   refuse an otherwise fully-answerable required field. Later banks now win by
   normalized question text (the caller's bank always passed second, so it wins).
3. **`normalize_label`**: turned "U.S." into "u s" (a space, not a deletion), so it
   never equalled "US". Periods are now dropped outright.
4. **Ashby**: a native `<select>` and a radiogroup were collapsed into the same engine
   kind, so `fill_page` called `.check()` on a dropdown and looked up a CSS id equal to
   an option VALUE rather than a real DOM id. Native selects now get their own kind and
   a `"choose"` verb (`select_option(value=...)`).
5. **Greenhouse `multi_select`**: the `multi` flag was accepted but never read, so a
   bank answer naming more than one option silently kept only one and reported the
   question as filled. Now defers to a human when more than one distinct option matches
   (the wire format genuinely cannot carry two values under one key — see Known
   limitations).
6. **`EEO_LABEL_RE`**: did not match the plain phrasing "What is your gender?" (only
   "gender identity" or a label starting with "gender"). Broadened to `\bgender\b`.

All six are now regression-tested (`test_*_defers_never_declines`,
`test_merging_an_email_bank_entry...`, `test_a_native_select_control_is_chosen...`,
`test_multi_select_with_more_than_one_matched_option...`,
`test_abbreviation_with_periods_now_matches`). Full suite: 702/702 passing.
