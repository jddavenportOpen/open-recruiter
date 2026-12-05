"""Hard facts are typed by code, never by the model (PRD 3.3: "The fill model sees placeholders such as
{phone}. Hard facts (address, phone, work authorization, salary, demographic answers) are typed by local
code from SQLite.") -- and by the time a question reaches this package at all, the deterministic bank
lookup (`openrecruiter.apply.answer_for`) has already failed to answer it outright, so these fields only
ever reach the model as placeholder TOKENS inside free text the model is composing for some OTHER
question ("best way to reach you" -> "You can reach me at {phone}."), never as a value the model has to
know to pick a closed option correctly. If a closed option's correctness depends on a hard fact's actual
value, that question belongs on the deterministic path (`answer_for`/the bank), not here -- this package
never decides Yes/No/a number from a hard fact it cannot see.

This halves the PII surface of every call this engine makes: the real phone number, salary figure, or
work-authorization status is substituted into the final typed string by `substitute()`, AFTER the model's
turn is over, so it was never present in a prompt sent to any provider's API.
"""
from __future__ import annotations

import re

#: PRD 3.3's own list, verbatim: "address, phone, work authorization, salary, demographic answers."
#: `email` and `name` are deliberately NOT here -- every ATS needs them verbatim and unparaphrased on
#: nearly every form, so they are typed by code directly (never routed through this package at all,
#: same as the bank-exact-match path in answer_for) rather than placeholder-swapped through a model call
#: that has no reason to touch them.
HARD_FIELDS = (
    "phone", "address", "location", "work_authorization", "sponsorship_needed",
    "salary", "salary_expectation", "date_of_birth", "ssn", "gender", "ethnicity",
    "veteran_status", "disability_status",
)

_TOKEN = re.compile(r"\{([a-z0-9_]+)\}")


def placeholder_block(bank: dict) -> str:
    """The lines of a sheet that describe a HARD field: the field NAME only, as a token, never its value.
    A field in `bank` but not in HARD_FIELDS is the caller's job to render as real text elsewhere."""
    lines = []
    for key in HARD_FIELDS:
        if key in bank and bank[key] not in (None, ""):
            lines.append(f"{key}: {{{key}}}  (a placeholder token -- write it literally if you need this "
                         f"fact; the real value is typed in afterward and you will never see it)")
    return "\n".join(lines)


def used_placeholders(text: str) -> set[str]:
    return set(_TOKEN.findall(str(text or "")))


def _render(value) -> str:
    """str(True) == "True" is not a word any form expects for a checkbox-shaped fact (the same anti-
    pattern openrecruiter/apply.py's `_committed`/`wire()` already refuse for a typed form field) --
    a bool hard fact renders as Yes/No instead."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


def substitute(text: str, bank: dict) -> tuple[str, set[str]]:
    """(final_text, unresolved) -- every `{key}` in `text` replaced with `bank[key]` when `key` is a known
    HARD field and present in `bank`; a token that is neither is left untouched and reported in
    `unresolved` (the caller parks the field rather than typing a literal "{made_up_token}" into a form)."""
    unresolved: set[str] = set()

    def _sub(m: re.Match) -> str:
        key = m.group(1)
        if key in HARD_FIELDS and key in bank and bank[key] is not None and bank[key] != "":
            return _render(bank[key])
        unresolved.add(key)
        return m.group(0)

    return _TOKEN.sub(_sub, str(text or "")), unresolved
