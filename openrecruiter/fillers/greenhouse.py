"""Schema-mapped filler for Greenhouse, built off the PUBLIC Job Board API.

The receipt for every claim below: `GET https://boards-api.greenhouse.io/v1/
boards/{token}/jobs/{id}?questions=true` on a real, live posting
(stripe:8138044, fetched 2026-12-05) returns a `questions` array shaped
exactly like what this module parses -- `label`, `required`, and a `fields`
list of `{name, type, values}`, where `type` is one of `input_text`,
`textarea`, `input_file`, `input_hidden`, `multi_value_single_select`, or
`multi_value_multi_select`, and `values` on a select field is
`[{label, value}, ...]` -- the thing we POST back is `value` (frequently a
Greenhouse-internal integer), never the label a human reads. The same payload
carries `location_questions` (hidden geocode fields a browser fills silently)
and `demographic_questions` (EEO self-ID -- see `_is_sensitive` below).

Why this module calls into `openrecruiter.apply` instead of reinventing a
submit path: Greenhouse's hosted apply page (`job-boards.greenhouse.io/...`)
is a plain server-rendered HTML `<form>` -- `apply.py`'s `preflight`/`submit`
already read it correctly today (92.7% finish per the PRD's JD-only numbers),
and they own the hard-won failure modes this task is NOT re-solving: iframe
confirmations, CSRF-carried hidden fields, redirect-chain SSRF, the
could-not-look-vs-nothing-there distinction. Forking that logic to save one
import would duplicate every one of those protections with no new protection
to show for it. So `build_packet` here produces exactly the thing
`apply.submit` already accepts -- an `ApplyPacket` -- and changes nothing in
`apply.py`. The schema API buys us two things the HTML scrape alone could not:
the authoritative field NAME to POST to (`question_68660100`, not a guess from
the visible label) and the select OPTIONS' real values, which are not present
in the rendered page as anything but an opaque select element the HTML parser
would also have to decode -- so this is additive precision, not a parallel
path.
"""
from __future__ import annotations

import dataclasses
import re
import urllib.parse
from typing import Callable

from ..apply import NEEDS_HUMAN, Answer, ApplyPacket, answer_for
from .schema import (FieldSpec, FillStats, FormSchema, Question, is_decline_option,
                     is_eeo_label, match_option, normalize_label)

__all__ = ["GREENHOUSE_JOBS_URL", "parse_job_url", "schema_url", "parse_schema",
           "fetch_schema", "split_name", "identity_bank", "build_packet"]

GREENHOUSE_JOBS_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{job_id}?questions=true"

# Greenhouse field "type" strings -> our engine-neutral kind.
_KIND = {
    "input_text": "text", "input_email": "text", "input_tel": "text",
    "textarea": "textarea", "input_file": "file", "input_hidden": "hidden",
    "multi_value_single_select": "select", "multi_value_multi_select": "multi_select",
}

# Greenhouse's own EEO block, when present, lives under this separate key --
# never under "questions". Treating it as sensitive by WHICH KEY it came from
# (not by guessing from label text) means a company phrasing a work-history
# question in EEOC-adjacent words can never be miscategorised as sensitive.
_DEMOGRAPHIC_KEY = "demographic_questions"
_LOCATION_KEY = "location_questions"
_STANDARD_QUESTIONS_KEY = "questions"

_JOB_URL_RE = re.compile(
    r"^https?://(?:[\w-]+\.)?greenhouse\.io/(?P<token>[\w-]+)/jobs/(?P<job_id>\d+)", re.I)


def parse_job_url(url: str) -> tuple:
    """`(token, job_id)` out of a Greenhouse board/apply url, or raise ValueError.

    Handles both the embedded form (`company.com/careers?gh_jid=123` has no
    token in the HOST; the caller must already know the token) and the hosted
    form (`job-boards.greenhouse.io/<token>/jobs/<id>` and the older
    `boards.greenhouse.io/<token>/jobs/<id>`), plus `?gh_jid=` as a fallback id.
    """
    m = _JOB_URL_RE.match(url or "")
    if m:
        return m.group("token"), m.group("job_id")
    q = urllib.parse.urlsplit(url or "")
    jid = urllib.parse.parse_qs(q.query).get("gh_jid", [None])[0]
    if jid and jid.isdigit():
        raise ValueError(
            f"{url!r} carries gh_jid={jid} but no greenhouse.io host to read the "
            f"token from; pass the board token explicitly for an embedded posting")
    raise ValueError(f"{url!r} does not look like a Greenhouse job url")


def schema_url(token: str, job_id: str) -> str:
    return GREENHOUSE_JOBS_URL.format(
        token=urllib.parse.quote(str(token), safe=""),
        job_id=urllib.parse.quote(str(job_id), safe=""))


def _field_specs(raw_fields) -> tuple:
    out = []
    for f in raw_fields or []:
        if not isinstance(f, dict):
            continue
        name = f.get("name")
        if not name:
            continue
        kind = _KIND.get(f.get("type"), "text")
        opts = tuple((v.get("label", ""), v.get("value")) for v in (f.get("values") or [])
                    if isinstance(v, dict))
        out.append(FieldSpec(name=str(name), kind=kind, wire_name=str(name), options=opts))
    return tuple(out)


def _questions_from(raw_list, *, sensitive: bool) -> list:
    out = []
    for q in raw_list or []:
        if not isinstance(q, dict):
            continue
        fields = _field_specs(q.get("fields"))
        if not fields:
            continue
        label = str(q.get("label") or "").strip()
        key = fields[0].name
        # Sensitivity is the OR of two signals: which payload key this
        # question arrived under (Greenhouse's own `demographic_questions`
        # split), and the label itself -- a real posting (airbnb:8376045)
        # puts "Gender" in the ordinary `questions` array, so the key alone
        # would miss it. See `schema.is_eeo_label`'s docstring for the receipt.
        out.append(Question(key=key, label=label, required=bool(q.get("required")),
                             fields=fields, description=str(q.get("description") or ""),
                             sensitive=sensitive or is_eeo_label(label)))
    return out


def parse_schema(job: dict) -> FormSchema:
    """The job payload's `questions` + `demographic_questions` +
    `location_questions`, as one flat, typed `FormSchema`.

    Location questions (geocoded lat/long/location, all hidden) are included
    so `build_packet` can see them and leave them alone -- they are NOT this
    module's to answer; a browser fills them from its own geolocation, and
    typing a guess into a hidden field a human never saw is exactly the kind
    of silent fabrication this whole codebase refuses to do elsewhere.
    """
    if not isinstance(job, dict):
        raise TypeError(f"expected the job payload dict, got {type(job).__name__}")
    questions = (_questions_from(job.get(_STANDARD_QUESTIONS_KEY), sensitive=False)
                + _questions_from(job.get(_DEMOGRAPHIC_KEY), sensitive=True)
                + _questions_from(job.get(_LOCATION_KEY), sensitive=False))
    return FormSchema(source="greenhouse", questions=tuple(questions))


def fetch_schema(fetch_json: Callable[[str], dict], token: str, job_id: str) -> tuple:
    """`(job_payload, FormSchema)`. `fetch_json` is injected -- e.g.
    `openrecruiter.boards.BoardClient().fetch_json` -- so tests never touch a
    network, matching the rest of this codebase's fetcher-injection pattern."""
    job = fetch_json(schema_url(token, job_id))
    return job, parse_schema(job)


def split_name(full_name: str) -> tuple:
    parts = str(full_name or "").strip().split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def identity_bank(applicant_name: str = "", applicant_email: str = "",
                  phone: str = "") -> dict:
    """Wrap the applicant's own identity into the same bank shape `answer_for`
    already reads, so first/last/full name, email and phone go through the
    ONE answer-matching path every other question uses -- no second code path
    that could drift from `answer_for`'s rules about what counts as committed.
    """
    first, last = split_name(applicant_name)
    entries = []
    if first:
        entries.append({"id": "first_name", "question": "First Name", "value": first,
                        "aliases": ["first name", "legal first name"]})
    if last:
        entries.append({"id": "last_name", "question": "Last Name", "value": last,
                        "aliases": ["last name", "legal last name", "surname"]})
    if applicant_name.strip():
        entries.append({"id": "full_name", "question": "Full Name", "value": applicant_name.strip(),
                        "aliases": ["name", "preferred name", "full legal name"]})
    if applicant_email.strip():
        entries.append({"id": "email", "question": "Email", "value": applicant_email.strip(),
                        "aliases": ["email address"]})
    if phone.strip():
        entries.append({"id": "phone", "question": "Phone", "value": phone.strip(),
                        "aliases": ["phone number", "mobile", "mobile phone"]})
    return {"answers": entries}


def _merge_banks(*banks) -> dict:
    """Later banks WIN for the same normalized question, rather than piling up
    a second entry `answer_for` would then see as an unresolvable tie.

    `identity_bank(...)` is always merged FIRST, the caller's own bank SECOND
    -- a real fact bank that also happens to carry its own "Email" entry (a
    reasonable thing for one to do) must not collide with the auto-generated
    identity entry and block an otherwise fully-answerable required field.
    Collapsing by normalized question text, keeping the LAST writer, is the
    same "later wins" rule a human would expect from two sources of the same
    fact; it is not a guess about which value is more correct, it is a
    deliberate precedence order the caller controls by argument position.
    """
    by_qn: dict = {}
    order: list = []
    for b in banks:
        if not isinstance(b, dict):
            continue
        raw = b.get("answers", b)
        items = []
        if isinstance(raw, dict):
            items = [dict(v, id=v.get("id", k)) if isinstance(v, dict) else {"id": k, "value": v}
                    for k, v in raw.items()]
        elif isinstance(raw, list):
            items = [v for v in raw if isinstance(v, dict)]
        for it in items:
            qn = normalize_label(str(it.get("question") or it.get("id") or ""))
            if qn not in by_qn:
                order.append(qn)
            by_qn[qn] = it
    return {"answers": [by_qn[qn] for qn in order]}


def _answer_text(label: str, description: str, bank: dict, model) -> Answer:
    a = answer_for(label, bank)
    if not a.needs_human:
        return a
    if model is None:
        return a
    # The model is consulted ONLY after the bank has nothing -- it is the
    # pluggable fallback the brief asks for, never the first move, and never
    # for a sensitive question (build_packet never calls this for one).
    try:
        text = model(label, description)
    except Exception as e:                           # noqa: BLE001 -- a model fault defers, it never crashes a fill
        return Answer(NEEDS_HUMAN, reason=f"model callback raised {type(e).__name__}: {e}")
    if not text or not str(text).strip():
        return Answer(NEEDS_HUMAN, reason="model callback returned nothing usable")
    return Answer(str(text).strip(), source="model", reason="unmapped free text, model-answered")


def _fill_select(field: FieldSpec, label: str, description: str, bank: dict, model,
                 *, multi: bool) -> tuple:
    """`(Answer, used_model: bool)` for a select/multi_select field.

    `multi` gates ONE thing: whether a bank answer naming more than one
    distinct option is an ambiguity this wire format cannot carry (a flat
    `dict[str, str]`, one value per field name -- see `ApplyPacket.wire`) or
    an outright error on a single-select. Picking just the first of several
    intended selections and reporting the question as filled would silently
    under-answer a real "select all that apply" question; refusing is the
    same discipline `answer_for` already applies to an ambiguous free-text
    match.
    """
    text_answer = answer_for(label, bank)
    if not text_answer.needs_human and multi:
        parts = [p.strip() for p in re.split(r"[,;]", str(text_answer.value)) if p.strip()]
        distinct_matches = {match_option(field.options, p) for p in parts
                            if match_option(field.options, p) is not None}
        if len(distinct_matches) > 1:
            return Answer(NEEDS_HUMAN, reason=(
                f"the bank answers {label!r} with more than one option ({text_answer.value!r}), "
                f"and this multi-select question's wire format can only carry one value -- "
                f"a human picks which")), False
    picked = (match_option(field.options, text_answer.value)
             if not text_answer.needs_human else None)
    used_model = False
    if picked is None and model is not None:
        try:
            wanted = model(label, description)
        except Exception as e:                        # noqa: BLE001
            wanted = None
            model_err = f"{type(e).__name__}: {e}"
        else:
            model_err = ""
        if wanted:
            picked = match_option(field.options, wanted)
            used_model = picked is not None
    if picked is None and not text_answer.needs_human:
        return Answer(NEEDS_HUMAN, reason=(
            f"the bank answered {label!r} as {text_answer.value!r}, but no option on "
            f"this form matches it -- picking the nearest option would be a guess")), False
    if picked is None:
        return Answer(NEEDS_HUMAN, reason="no bank or model answer matched an option on "
                                          "this select"), used_model
    lbl, value = picked
    return Answer(value, source=text_answer.source or ("model" if used_model else ""),
                 matched=text_answer.matched, reason=f"matched option {lbl!r}"), used_model


def _fill_sensitive(question: Question, bank: dict) -> Answer:
    """EEO/self-ID questions: only a bank entry the human explicitly set, or
    the form's own decline option. NEVER the model -- there is no honest way
    for a model to infer someone's race, gender, veteran or disability status,
    and the hard rule against attestation answers applies hardest here.

    A CONFIRMED bank answer that does not match any option on THIS form is
    not the same fact as "the bank has nothing" -- it must defer to a human
    rather than silently falling through to the decline option, which would
    discard a real, honestly-given answer with no trace of having done so.
    """
    field = question.primary
    if field is None:
        return Answer(NEEDS_HUMAN, reason="sensitive question has no answerable field")
    text_answer = answer_for(question.label, bank)
    if not text_answer.needs_human:
        if not field.options:
            return text_answer
        picked = match_option(field.options, text_answer.value)
        if picked is not None:
            return Answer(picked[1], source=text_answer.source, reason=f"matched option {picked[0]!r}")
        return Answer(NEEDS_HUMAN, reason=(
            f"the bank answered this self-ID question as {text_answer.value!r}, but no "
            f"option on this form matches it -- a human resolves it, it is never silently "
            f"declined in place of a real answer"))
    decline = next((lbl_val for lbl_val in field.options if is_decline_option(lbl_val[0])), None)
    if decline is not None:
        return Answer(decline[1], source="decline-default",
                      reason=f"no confirmed answer on file; declined via {decline[0]!r}")
    return Answer(NEEDS_HUMAN, reason=(
        "self-ID question with no confirmed bank answer and no decline option on "
        "this form; a human answers it"))


def build_packet(schema: FormSchema, *, applicant_name: str = "", applicant_email: str = "",
                 phone: str = "", bank: dict | None = None, uploads: tuple = (),
                 model: Callable[[str, str], str] | None = None) -> tuple:
    """`(ApplyPacket, FillStats)`.

    `model` is called ONLY for a free-text or select question the bank and
    the decline-option rule both leave unanswered, and ONLY when `schema`
    marks it non-sensitive -- `signature:(label, description) -> str | None`.
    Returning falsy defers to a human, same as the bank.
    """
    full_bank = _merge_banks(identity_bank(applicant_name, applicant_email, phone), bank or {})
    fields: dict = {}
    needs_human, declined = [], []
    total_req = total_opt = filled_req = filled_opt = 0

    for q in schema.questions:
        field = q.primary
        if field is None:
            continue
        if field.kind == "hidden":
            continue        # the employer's own machinery; never ours to answer

        if field.kind == "file":
            # Named match only, exactly like `apply.bind_uploads` -- never a
            # positional fallback. An Upload's `field` is set by the caller to
            # the control it is meant for (Greenhouse always names this one
            # "resume" or "cover_letter"), so there is no ambiguity to guess
            # through, and no reason to invent one.
            up = next((u for u in uploads if u.field == field.wire_name), None)
            if up is not None:
                # Satisfied via `packet.uploads`, not `fields` -- `apply.preflight`
                # checks `upload_for(name)` for a file control, and `deferred()`
                # would otherwise see a fabricated NEEDS_HUMAN entry here and
                # block a submission that is actually complete.
                ans = None
            else:
                alt = next((f for f in q.fields if f.kind == "textarea"), None)
                if alt is not None:
                    ans = _answer_text(q.label, q.description, full_bank, model)
                    field = alt
                else:
                    ans = Answer(NEEDS_HUMAN, reason="file question with no upload bound and no text alternative")
        elif q.sensitive:
            ans = _fill_sensitive(q, full_bank)
            if ans.source == "decline-default":
                declined.append(q.key)
        elif field.kind in ("select", "multi_select"):
            ans, _used_model = _fill_select(field, q.label, q.description, full_bank, model,
                                            multi=field.kind == "multi_select")
        else:
            ans = _answer_text(q.label, q.description, full_bank, model)

        answered = ans is not None and not ans.needs_human
        bound_upload = ans is None     # satisfied via `packet.uploads`, not `fields`
        if ans is not None and ans.needs_human:
            needs_human.append(q.key)
            if q.required:
                # Keep it in `fields` so `apply.submit`'s `deferred()` check
                # BLOCKS rather than silently sending the form without it.
                fields[field.wire_name] = ans
            # An optional question with no answer is simply omitted: typing the
            # sentinel into an optional field would make `deferred()` block a
            # submission that was never missing anything required.
        elif ans is not None:
            fields[field.wire_name] = ans

        if q.required:
            total_req += 1
            if answered or bound_upload:
                filled_req += 1
        else:
            total_opt += 1
            if answered or bound_upload:
                filled_opt += 1

    packet = ApplyPacket(fields=fields, applicant_name=applicant_name,
                         applicant_email=applicant_email, uploads=tuple(uploads))
    stats = FillStats(total_required=total_req, filled_required=filled_req,
                      total_optional=total_opt, filled_optional=filled_opt,
                      needs_human=tuple(needs_human), decline_selected=tuple(declined))
    return packet, stats
