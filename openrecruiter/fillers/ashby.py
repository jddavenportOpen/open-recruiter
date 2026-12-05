"""Browser-rendered filler for Ashby.

The receipts (read-only, fetched 2026-12-05, no application ever submitted):

  * Ashby's public Job Board API (`GET https://api.ashbyhq.com/posting-api/
    job-board/{boardToken}`) returns job LISTINGS -- title, department,
    location, `jobUrl`, `applyUrl` -- and NOTHING about the application
    form. There is no public, documented API this module can read a question
    schema from, unlike Greenhouse (see `greenhouse.py`).
  * The hosted apply page (`https://jobs.ashbyhq.com/{org}/{jobId}/
    application`) ships as `<div id="root"></div>` plus a bundled React app
    -- zero `<input>`/`<select>`/`<form>` elements exist in the HTML a plain
    GET returns. `openrecruiter.apply`'s urllib-based `read_back`/`preflight`
    -- the machinery that drives and verifies the Greenhouse submission --
    sees an EMPTY page here, every single time, schema or no schema.
  * Submission is a GraphQL mutation the hydrated app calls, not a classic
    form POST. `apply.py`'s submit path has nothing to call even if this
    module invented field names for it.

So this module never calls into `apply.py`, and it is not trying to: a
schema with no public source cannot feed a submit path that does not exist
for this ATS. What a real browser renders, once Ashby's JS runs, is
dependable: every question sits inside one
`.ashby-application-form-field-entry[data-field-path]` element, with its
label in a `label.ashby-application-form-question-title` child whose class
list carries a `_required_...` token exactly when the question is required.
That boundary and that class convention -- not the field's visible text, which
a redesign could reword any day -- is what `extract_schema` keys off, and it
was read off a REAL posting
(`jobs.ashbyhq.com/Ashby/7458d4e9-da2e-47bd-98cb-adfda43d42b2/application`),
not guessed from Ashby's marketing docs.

`page` is accepted as a duck-typed protocol (`evaluate`, `locator`,
`screenshot`) -- never imported from `playwright` -- so this stdlib-only
package gains no new runtime dependency; the caller (the browser hub, or a
fake object in a test) supplies whatever implements it.

This module FILLS and SCREENSHOTS. It never finds, let alone clicks, a
submit/continue button -- that is a real GraphQL mutation this lane was told
not to build, and Lane A or the apply desk owns the human-approved submit
step for any ATS that needs a browser at all.
"""
from __future__ import annotations

import dataclasses
from typing import Callable

from ..apply import NEEDS_HUMAN, Answer, answer_for
from .schema import (FieldSpec, FillStats, FormSchema, Question, is_decline_option,
                     is_eeo_label, match_option)

__all__ = ["EXTRACT_JS", "extract_schema", "FillAction", "FillPlan", "plan_fill",
           "fill_page", "render_and_fill"]

# One `evaluate()` round-trip: walk every field-entry once, classify its
# control, and return plain data. Grouping radios/checkboxes by ANY generic
# DOM-proximity heuristic was tried and measurably wrong (it mis-grouped the
# age-range question under a sibling's label on the real posting above); the
# `<fieldset>` Ashby itself renders around a radio/checkbox GROUP, and the
# `.ashby-application-form-field-entry` boundary Ashby renders around every
# question including a lone checkbox, are both authoritative because Ashby
# drew them, not because this module inferred them.
EXTRACT_JS = r"""
() => {
  // A question is EITHER a `.ashby-application-form-field-entry` wrapper div
  // (every text/email/file/single-checkbox question) OR, for a radio or
  // checkbox GROUP, the `<fieldset>` itself -- Ashby does not additionally
  // wrap those fieldsets in a `-field-entry` div, so selecting only the div
  // silently drops every multi-option question including the entire EEO
  // section. Verified against a real posting: without the fieldset half of
  // this selector, age/gender/ethnicity/community questions vanish from the
  // schema with no error, which is exactly the kind of fabricated-by-omission
  // gap this codebase refuses elsewhere.
  const entries = Array.from(document.querySelectorAll(
    '.ashby-application-form-field-entry, '
    + 'fieldset[class*="ashby-application-form-input-radio-group"], '
    + 'fieldset[class*="ashby-application-form-input-checkbox-group"]'));
  function optLabel(scope, el) {
    const byFor = el.id && scope.querySelector(`label[for="${el.id}"]`);
    return (byFor ? byFor.innerText : (el.getAttribute('aria-label') || el.value || el.name || '')).trim();
  }
  return entries.map(entry => {
    const title = entry.querySelector('label.ashby-application-form-question-title')
      || (entry.matches('fieldset') ? entry.querySelector(':scope > label') : null);
    const label = title ? title.innerText.trim() : '';
    const required = !!(title && /_required_/.test(title.className));
    const fieldPath = entry.getAttribute('data-field-path')
      || (title && title.getAttribute('for')) || '';
    const fileInput = entry.querySelector('input[type=file]');
    const fieldset = entry.matches('fieldset') ? entry : entry.querySelector('fieldset');
    const select = entry.querySelector('select');
    const textarea = entry.querySelector('textarea');
    const textInput = entry.querySelector(
      'input[type=text], input[type=email], input[type=tel], input:not([type])');
    const radiosInSet = fieldset ? fieldset.querySelectorAll('input[type=radio]') : [];
    const checksInSet = fieldset ? fieldset.querySelectorAll('input[type=checkbox]') : [];
    const soloCheckbox = (!fieldset) ? entry.querySelector('input[type=checkbox]') : null;

    let kind = 'unknown', options = [], controlId = null;
    if (fileInput) { kind = 'file'; controlId = fileInput.id || fieldPath; }
    else if (radiosInSet.length) {
      kind = 'radiogroup';
      options = Array.from(radiosInSet).map(r => ({ label: optLabel(fieldset, r), id: r.id }));
    } else if (checksInSet.length) {
      kind = 'checkboxgroup';
      options = Array.from(checksInSet).map(c => ({ label: optLabel(fieldset, c), id: c.id }));
    } else if (soloCheckbox) { kind = 'yesno'; controlId = soloCheckbox.id; }
    else if (select) {
      kind = 'select'; controlId = select.id;
      options = Array.from(select.options).map(o => ({ label: o.textContent.trim(), id: o.value }));
    } else if (textarea) { kind = 'textarea'; controlId = textarea.id; }
    else if (textInput) { kind = 'text'; controlId = textInput.id; }

    return { fieldPath, label, required, kind, options, controlId };
  });
}
"""

@dataclasses.dataclass(frozen=True)
class FillAction:
    field_path: str
    label: str
    verb: str                     # "fill" | "check" | "select" | "upload" | "needs_human"
    control_id: str | None = None
    value: str = ""               # text to type, or the chosen option's control id / select value
    reason: str = ""


@dataclasses.dataclass(frozen=True)
class FillPlan:
    actions: tuple = ()           # tuple[FillAction, ...]
    schema: FormSchema | None = None


def _as_field(row: dict) -> FieldSpec:
    # A real `<select>` and a radiogroup both resolve an answer to an OPTION
    # the same way (`match_option` against `field.options`), but they are
    # driven on screen completely differently: a radiogroup is a set of
    # independently-clickable controls, each with its OWN dom id (the matched
    # option's "id" IS the control to click); a `<select>` is ONE control
    # whose id never changes, and the option's "id" here is actually its
    # `value` attribute, passed to `select_option(value=...)`, never used as
    # a selector. Collapsing both into one "select" kind made `fill_page`
    # call `.check()` on a `<select>` and look up a CSS id equal to an option
    # VALUE that is not a DOM id at all -- so they get distinct engine kinds.
    kind_map = {"radiogroup": "select", "checkboxgroup": "multi_select",
               "select": "native_select", "yesno": "checkbox", "unknown": "text"}
    kind = kind_map.get(row.get("kind"), row.get("kind") or "text")
    opts = tuple((o.get("label", ""), o.get("id")) for o in (row.get("options") or []))
    name = row.get("controlId") or row.get("fieldPath") or ""
    return FieldSpec(name=name, kind=kind, wire_name=None, options=opts)


def extract_schema(raw_rows: list) -> FormSchema:
    """`raw_rows` is exactly what `EXTRACT_JS` returns -- a list of plain
    dicts, so this function (and everything it calls) is testable with a
    literal Python list and never needs a real browser."""
    questions = []
    for row in raw_rows or []:
        if not isinstance(row, dict) or not row.get("label"):
            continue
        field = _as_field(row)
        sensitive = is_eeo_label(row["label"])
        questions.append(Question(key=row.get("fieldPath") or field.name, label=row["label"],
                                  required=bool(row.get("required")), fields=(field,),
                                  sensitive=sensitive))
    return FormSchema(source="ashby", questions=tuple(questions))


def _fill_one(q: Question, bank: dict, model) -> FillAction:
    field = q.primary
    if field is None:
        return FillAction(q.key, q.label, "needs_human", reason="no control found for this question")

    kind = field.kind
    if kind == "checkbox":
        # a single yes/no toggle, not an EEO group
        a = answer_for(q.label, bank)
        if a.needs_human and model is not None:
            try:
                text = model(q.label, "")
            except Exception:                        # noqa: BLE001
                text = None
            a = Answer(text, source="model") if text else a
        if a.needs_human:
            return FillAction(q.key, q.label, "needs_human", control_id=field.name,
                              reason=a.reason or "no bank or model answer")
        truthy = str(a.value).strip().casefold() in ("yes", "true", "y", "1")
        falsy = str(a.value).strip().casefold() in ("no", "false", "n", "0")
        if not (truthy or falsy):
            return FillAction(q.key, q.label, "needs_human", control_id=field.name,
                              reason=f"{a.value!r} is not a yes/no answer for a checkbox")
        return FillAction(q.key, q.label, "check" if truthy else "uncheck",
                          control_id=field.name, value=str(truthy))

    if kind in ("select", "multi_select", "native_select"):
        def choice(picked, reason):
            lbl, opt_value = picked
            if kind == "native_select":
                return FillAction(q.key, q.label, "choose", control_id=field.name,
                                  value=opt_value, reason=reason)
            return FillAction(q.key, q.label, "select", control_id=opt_value, value=lbl,
                              reason=reason)

        if q.sensitive:
            a = answer_for(q.label, bank)
            if not a.needs_human:
                picked = match_option(field.options, a.value)
                if picked is not None:
                    return choice(picked, f"matched option {picked[0]!r}")
                # A CONFIRMED answer that matches nothing on this form is not
                # "the bank has nothing" -- it must defer, never fall through
                # to the decline option and discard a real answer silently.
                return FillAction(q.key, q.label, "needs_human", control_id=field.name,
                                  reason=(f"the bank answered this self-ID question as "
                                         f"{a.value!r}, but no option on this form matches "
                                         f"it -- a human resolves it, it is never silently "
                                         f"declined in place of a real answer"))
            decline = next((o for o in field.options if is_decline_option(o[0])), None)
            if decline is not None:
                return choice(decline, "declined to self-identify")
            return FillAction(q.key, q.label, "needs_human", control_id=field.name,
                              reason="self-ID question with no confirmed answer and no "
                                     "decline option on this form")

        a = answer_for(q.label, bank)
        picked = match_option(field.options, a.value) if not a.needs_human else None
        if picked is None and model is not None:
            try:
                wanted = model(q.label, "")
            except Exception:                         # noqa: BLE001
                wanted = None
            if wanted:
                picked = match_option(field.options, wanted)
        if picked is None:
            return FillAction(q.key, q.label, "needs_human", control_id=field.name,
                              reason="no bank or model answer matched an option on this control")
        return choice(picked, f"matched option {picked[0]!r}")

    if kind == "file":
        # `plan_fill` handles the ONE case it can actually satisfy (a
        # `resume_path` was given) before ever calling this function; reaching
        # here means no path was bound, so this is a refusal, not an upload.
        return FillAction(q.key, q.label, "needs_human", control_id=field.name,
                          reason="a file question with no resume path bound by the caller")

    # text / textarea
    a = answer_for(q.label, bank)
    if a.needs_human and model is not None:
        try:
            text = model(q.label, "")
        except Exception as e:                        # noqa: BLE001
            text = None
        if text:
            a = Answer(str(text), source="model")
    if a.needs_human:
        return FillAction(q.key, q.label, "needs_human", control_id=field.name,
                          reason=a.reason or "no bank or model answer")
    return FillAction(q.key, q.label, "fill", control_id=field.name, value=str(a.value),
                      reason=a.reason)


def plan_fill(schema: FormSchema, *, applicant_name: str = "", applicant_email: str = "",
             phone: str = "", linkedin_url: str = "", bank: dict | None = None,
             resume_path: str | None = None,
             model: Callable[[str, str], str] | None = None) -> tuple:
    """`(FillPlan, FillStats)`. Identity fields ride the SAME `answer_for` bank
    every other question uses (see `greenhouse.identity_bank`) -- never a
    second ad hoc mapping that could answer "Email" differently here than it
    does on a Greenhouse form."""
    from .greenhouse import identity_bank, _merge_banks       # local import avoids a cycle at module load
    full_bank = _merge_banks(identity_bank(applicant_name, applicant_email, phone), bank or {})
    if linkedin_url.strip():
        full_bank["answers"].append({"id": "linkedin", "question": "LinkedIn Profile",
                                     "value": linkedin_url.strip(),
                                     "aliases": ["linkedin url", "linkedin"]})

    actions, needs_human, declined = [], [], []
    total_req = total_opt = filled_req = filled_opt = 0
    for q in schema.questions:
        field = q.primary
        if field is not None and field.kind == "file" and resume_path:
            act = FillAction(q.key, q.label, "upload", control_id=field.name, value=resume_path)
        else:
            act = _fill_one(q, full_bank, model)
        actions.append(act)
        answered = act.verb not in ("needs_human",)
        if act.verb == "needs_human":
            needs_human.append(q.key)
        if act.reason == "declined to self-identify":
            declined.append(q.key)
        if q.required:
            total_req += 1
            filled_req += 1 if answered else 0
        else:
            total_opt += 1
            filled_opt += 1 if answered else 0

    stats = FillStats(total_required=total_req, filled_required=filled_req,
                      total_optional=total_opt, filled_optional=filled_opt,
                      needs_human=tuple(needs_human), decline_selected=tuple(declined))
    return FillPlan(actions=tuple(actions), schema=schema), stats


def fill_page(page, plan: FillPlan) -> tuple:
    """Execute a `FillPlan` against a real (or fake, in tests) Playwright-shaped
    `page`. Returns the tuple of `(action, error_or_None)` for every action
    that was NOT `needs_human`/`uncheck`-no-op, so a caller can tell a control
    that vanished between extraction and fill from one that was never
    attempted. Never calls anything resembling a submit control."""
    results = []
    for act in plan.actions:
        if act.verb in ("needs_human",):
            continue
        try:
            if act.verb == "fill":
                page.locator(f"#{_css_escape(act.control_id)}").fill(act.value)
            elif act.verb == "check":
                page.locator(f"#{_css_escape(act.control_id)}").check()
            elif act.verb == "uncheck":
                pass        # default state; nothing to click
            elif act.verb == "select":
                page.locator(f"#{_css_escape(act.control_id)}").check()
            elif act.verb == "choose":
                page.locator(f"#{_css_escape(act.control_id)}").select_option(value=act.value)
            elif act.verb == "upload":
                page.locator(f"#{_css_escape(act.control_id)}").set_input_files(act.value)
            results.append((act, None))
        except Exception as e:                        # noqa: BLE001 -- recorded, never raised past the batch
            results.append((act, f"{type(e).__name__}: {e}"))
    return tuple(results)


def _css_escape(ident: str) -> str:
    """Ashby's control ids are UUID-ish with hyphens, which are legal in a CSS
    id selector unescaped; this exists for the rare id that is not (a leading
    digit, or one that starts with the systemfield underscore)."""
    if not ident:
        return ident
    if ident[0].isdigit():
        return f"\\3{ident[0]} {ident[1:]}"
    return ident


def render_and_fill(page, url: str, *, applicant_name: str = "", applicant_email: str = "",
                    phone: str = "", linkedin_url: str = "", bank: dict | None = None,
                    resume_path: str | None = None, model=None,
                    screenshot_path: str | None = None, nav_timeout_ms: int = 30000) -> dict:
    """Navigate, extract, plan, fill, screenshot. Never submits.

    Returns a plain dict (not a dataclass) so a caller logging this to a JSON
    fixture or a dry-run report does not need to know this module's types.
    """
    page.goto(url, timeout=nav_timeout_ms, wait_until="networkidle")
    page.wait_for_timeout(1500)        # let the hydrated form finish rendering its fields
    raw_rows = page.evaluate(EXTRACT_JS)
    schema = extract_schema(raw_rows)
    plan, stats = plan_fill(schema, applicant_name=applicant_name, applicant_email=applicant_email,
                            phone=phone, linkedin_url=linkedin_url, bank=bank,
                            resume_path=resume_path, model=model)
    exec_results = fill_page(page, plan)
    errors = [(a.label, e) for a, e in exec_results if e]
    if screenshot_path:
        page.screenshot(path=screenshot_path, full_page=True)
    return {"url": url, "stats": stats, "plan": plan, "exec_errors": errors,
           "screenshot_path": screenshot_path}
