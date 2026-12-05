"""The import surface Railgun uses to try a code filler before its agent loop.

Off by default. `OPENRECRUITER_CODE_FILLER_ENABLED=1` is the only switch --
set nowhere in this repo, so a plain checkout changes NOTHING about Railgun's
live behaviour (PRD common rule: "Never... change Railgun's live behaviour
except behind a flag that defaults OFF").

Why a thin adapter instead of Railgun importing `greenhouse.py`/`ashby.py`
directly: Railgun's own code never has to know these two fillers disagree
about almost everything (one returns an `ApplyPacket` for `apply.submit`, the
other returns a `FillPlan` for a Playwright page and submits nothing) --
`try_code_fill` hides that behind one return shape, and a `None` means
exactly one thing to a caller: "fall back to the agent loop", same as every
other escalate-on-miss rung in the cost model (PRD section 3.2 rule 5).
"""
from __future__ import annotations

import dataclasses
import os

from . import ashby as _ashby
from . import greenhouse as _greenhouse

__all__ = ["CODE_FILLER_ENABLED_VAR", "code_filler_enabled", "CodeFillResult", "try_code_fill"]

CODE_FILLER_ENABLED_VAR = "OPENRECRUITER_CODE_FILLER_ENABLED"


def code_filler_enabled() -> bool:
    return os.environ.get(CODE_FILLER_ENABLED_VAR, "") == "1"


@dataclasses.dataclass(frozen=True)
class CodeFillResult:
    ats: str                      # "greenhouse" | "ashby"
    packet: object = None         # an `apply.ApplyPacket`, Greenhouse only
    plan: object = None           # an `ashby.FillPlan`, Ashby only
    stats: object = None          # a `schema.FillStats`, either ATS


def try_code_fill(*, ats: str, fetch_json=None, token: str = "", job_id: str = "",
                  page=None, ashby_url: str = "", applicant_name: str = "",
                  applicant_email: str = "", phone: str = "", linkedin_url: str = "",
                  bank: dict | None = None, uploads: tuple = (), resume_path: str | None = None,
                  model=None) -> CodeFillResult | None:
    """`None` means "the flag is off, or this ATS has no code filler -- use
    the agent loop." Never raises for an unsupported `ats`; that is also a
    `None`, because a typo in a caller's `ats` string must fall back loudly
    to the thing that already works, not crash a queue.

    Greenhouse needs `fetch_json`, `token`, `job_id` (no network call made
    here beyond that one GET). Ashby needs a live `page` (Playwright-shaped;
    see `ashby.py`'s module docstring) and `ashby_url`; this function DOES
    navigate and fill that page (via `ashby.render_and_fill`) but never
    submits, matching every other rule in this package.
    """
    if not code_filler_enabled():
        return None
    if ats == "greenhouse":
        if fetch_json is None or not token or not job_id:
            return None
        _job, schema = _greenhouse.fetch_schema(fetch_json, token, job_id)
        packet, stats = _greenhouse.build_packet(
            schema, applicant_name=applicant_name, applicant_email=applicant_email,
            phone=phone, bank=bank, uploads=uploads, model=model)
        return CodeFillResult(ats="greenhouse", packet=packet, stats=stats)
    if ats == "ashby":
        if page is None or not ashby_url:
            return None
        result = _ashby.render_and_fill(
            page, ashby_url, applicant_name=applicant_name, applicant_email=applicant_email,
            phone=phone, linkedin_url=linkedin_url, bank=bank, resume_path=resume_path,
            model=model)
        return CodeFillResult(ats="ashby", plan=result["plan"], stats=result["stats"])
    return None
