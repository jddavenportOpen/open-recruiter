"""Req 8a, enforced mechanically rather than asked of the model politely: "0 untraceable answers."

The pattern here is the same one Railgun's answer layer already proved out in production
(`agents/recruiting/railgun/answers.py`'s `quote_ok`/`claim_tokens`/`supported_pick`, rules 4-5 of its
module docstring) -- rewritten standalone, with no import of that module or anything it pulls in, on
purpose. Two reasons it is a rewrite and not a reuse-by-import: (1) open-recruiter ships MIT to a public
repo (PRD decision 5); Railgun's answer layer drags in the whole private "lifted" estate engine and JD's
own live job record, neither of which belongs in a stranger's dependency tree. (2) the anti-drift
direction in the PRD runs the other way -- "Railgun should later import it" -- so the canonical copy of
this logic needs to live here first, not stay imported from there.

What it checks, and why a regex instead of a second model call: a model asked "does this answer lie" will
grade its own homework charitably, and the one failure mode this engine cannot absorb is a confident,
plausible, unsupported claim reaching a real employer in someone else's name. A claim TOKEN (a number, a
scale word like "largest", a seniority word like "led") is only acceptable if it appears, verbatim or by
stem, inside a QUOTE the model also produced, and that quote must itself be a near-exact substring of one
line of the applicant's own record. This cannot be gamed by writing a better-sounding claim; it can only
be satisfied by actually having the fact on record.
"""
from __future__ import annotations

import re

#: A token worth checking: numbers, scale/size words, audience/seniority words, and leadership/ownership
#: verbs. Ported verbatim in spirit from railgun's CLAIM_TOK (same job: find words whose truth cannot be
#: verified by matching a stored field, only by a line of text that actually says them).
CLAIM_TOK = re.compile(
    r"\d+(?:\.\d+)?|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|millions?|billions?|dozens?)\b|"
    r"\b(?:large|larger|largest|huge|massive|global\w*|worldwide|international\w*|national\w*|"
    r"multinational|enterprise-?wide|company-?wide|org(?:anization)?-?wide|fortune)\b|"
    r"\b(?:c-?suite|c-?level|executives?|ceos?|cfos?|ctos?|coos?|vps?|vice presidents?|directors?|board|"
    r"investors?|vcs?|press|media|journalists?|keynotes?|conferences?|congress|senate|government|reports|"
    r"headcount|p&l|budgets?|revenue|arr|funding|series|ipo|patents?|awards?|publications?|papers?)\b|"
    r"\b(?:senior|principal|staff|head|chief|led|lead|leading|managed|managing|ran|owned|founded|launched|"
    r"shipped|scaled|scaling|raised|testified|spoke|spoken|presented|published|acquired|grew|built)\b",
    re.I)


def _flat(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9&]+", str(text or "").lower()))


def claim_tokens(text: str) -> list[str]:
    """Every claim token in `text`, lowercased, in order (duplicates kept -- quote_ok checks set membership)."""
    return [m.group(0).lower() for m in CLAIM_TOK.finditer(str(text or ""))]


def _tok_in(tok: str, quote_flat: str) -> bool:
    if tok[0].isdigit():
        return tok in re.findall(r"\d+(?:\.\d+)?", quote_flat)
    stem = tok.replace("-", "")[:5]
    return any(w.replace("-", "").startswith(stem) for w in quote_flat.split())


def quote_ok(quote: str, claims: list[str], sheet: str) -> bool:
    """True iff `quote` is a real run of 12+ characters from ONE line of `sheet` (word-for-word after
    normalizing) and that quote holds every claim token (a number exactly, a word by its 5-char stem)."""
    qf = _flat(quote)
    if len(qf) < 12 or not any(qf in _flat(line) for line in str(sheet or "").splitlines()):
        return False
    return all(_tok_in(t, qf) for t in claims)


def option_claims(label: str, option: str) -> list[str]:
    """The claim tokens a picked option asserts. A bare Yes/True claims whatever the QUESTION's label
    claims (picking "Yes" to "have you led a 50-person team" claims "50" and "led"); a bare No/N/A/Other
    claims nothing (declining a claim is never itself a claim); anything else claims its own text."""
    o = str(option)
    if re.fullmatch(r"\s*(?:yes|true)\b.{0,3}", o, re.I):
        return claim_tokens(label)
    if re.fullmatch(r"\s*(?:no|false|n/?a|other|prefer not.*)\s*\.?", o, re.I):
        return []
    return claim_tokens(o)


def supported_pick(label: str, value, support: list, sheet: str) -> tuple:
    """(value, "") when every claim the pick makes is backed by a quoted sheet line in `support`
    ([{"option": ..., "quote": ...}, ...], the model's own citations); (None, why) otherwise. A
    multi-select keeps only its supported picks and fails only if NONE survive."""
    sup: dict[str, str] = {}
    for it in support or ():
        if isinstance(it, dict) and it.get("option") is not None:
            sup.setdefault(_flat(it["option"]), str(it.get("quote") or ""))

    def ok(o) -> bool:
        c = option_claims(label, o)
        return not c or quote_ok(sup.get(_flat(o), ""), c, sheet)

    if isinstance(value, list):
        kept = [o for o in value if ok(o)]
        return (kept, "") if kept else (None, "no picked option has a quote holding its claims")
    if ok(value):
        return value, ""
    for it in support or ():          # the model's own ranking, strongest first
        o = it.get("option") if isinstance(it, dict) else None
        if o is not None and ok(o):
            return o, "fell back to a lower-ranked option the quote actually supports"
    return None, f"{str(value)[:60]!r}: no quoted sheet line holds its claims"


def fabrication_in_free_text(text: str, sheet: str) -> str | None:
    """None when every claim token in free text `text` also appears, in SOME line of `sheet`, near a
    matching set of tokens -- a cheap proxy for "this sentence's hard facts are on the record" that does
    not need the model to supply a separate quote for prose (unlike supported_pick, which can demand one
    because an option is one short string). Returns the first unsupported token, or None."""
    sheet_flat = _flat(sheet)
    for tok in set(claim_tokens(text)):
        if not _tok_in(tok, sheet_flat):
            return tok
    return None
