"""Schema-mapped, deterministic code fillers for job-board application forms.

Two ATS, two different realities, and the module layout says so rather than
hiding it behind one interface that lies about either side:

  * Greenhouse publishes the question schema on its public Job Board API
    (`?questions=true`) AND serves the apply page as plain server-rendered
    HTML, so `greenhouse.py` builds an `openrecruiter.apply.ApplyPacket` and
    hands it to the EXISTING `apply.preflight`/`apply.submit` -- no fork, no
    second verifier. See `greenhouse.py`'s docstring for the receipts.
  * Ashby's public Job Board API carries no question schema at all, and its
    apply page is an empty `<div id="root">` filled in by a client-side
    GraphQL app -- there is no HTML form for `apply.py`'s urllib-based reader
    to see, with or without a schema. `ashby.py` renders the page in a real
    browser (Playwright, an OPTIONAL extra -- the core engine stays
    stdlib-only) and fills it there. It never calls apply.py's HTTP submit
    path, because there is no classic form POST to call it with.

Both sides share the bank-matching rules in `schema.py` so "how do we decide
an answer" is one piece of logic, not two that can drift.
"""
from __future__ import annotations

from .schema import (DECLINE_WORDS, FieldSpec, FillStats, FormSchema, Question,
                     is_decline_option, match_option)

__all__ = ["FieldSpec", "Question", "FormSchema", "FillStats",
           "match_option", "is_decline_option", "DECLINE_WORDS"]
