"""The ATS-neutral shape of "one question on an application form", and the
one set of rules both Greenhouse and Ashby use to turn a question into a
value -- so the two fillers can disagree about HOW they read a form without
being allowed to disagree about WHAT counts as an answer.

A `Question` is not always one text box. Greenhouse's "Resume/CV" question is
one question with two alternative fields (upload a file, or paste text) --
satisfying either satisfies the question. A select question carries its own
OPTIONS, because the value a form wants back ("748604371") is almost never the
text a human reads ("Australia"), and guessing that mapping from the label
alone is exactly the kind of guess `apply.py` already refuses to make for a
free-text answer.
"""
from __future__ import annotations

import dataclasses
import re

__all__ = ["FieldSpec", "Question", "FormSchema", "FillStats",
           "match_option", "is_decline_option", "DECLINE_WORDS",
           "normalize_label", "EEO_LABEL_RE", "is_eeo_label"]


def normalize_label(text: str) -> str:
    """Casefold, strip required-markers and punctuation, collapse whitespace.

    Kept separate from `apply.normalize` (which folds typography but keeps
    punctuation) because option labels are matched as whole normalized
    phrases, not scanned for inside page text -- "U.S." and "US" must compare
    equal, which `apply.normalize` alone does not do. Periods are DROPPED
    rather than turned into a space (unlike other punctuation) precisely so
    an acronym written with periods folds onto the same acronym without
    them -- replacing "." with a space would instead turn "U.S." into "u s",
    which still does not equal "us".
    """
    s = str(text or "").casefold()
    s = re.sub(r"\*\s*$", " ", s)                     # trailing "required" star
    s = re.sub(r"\((?:required|optional)\)", " ", s)
    s = s.replace(".", "")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return " ".join(s.split())


# Selecting one of these is a refusal to self-report, never a fabricated fact,
# so it is always truthful to pick one when the bank holds nothing and the
# question is not required. Order matters only for the type-stability of a
# frozenset lookup; it does not express a preference.
DECLINE_WORDS = frozenset({
    "decline to answer", "decline to self identify", "prefer not to answer",
    "prefer not to say", "i do not wish to answer",
    "i dont wish to answer", "i do not wish to self identify",
    "choose not to disclose", "do not wish to disclose",
    "not specified", "undisclosed",
})


def is_decline_option(label: str) -> bool:
    n = normalize_label(label)
    if n in DECLINE_WORDS:
        return True
    return "decline" in n or "prefer not" in n or "not wish" in n or "not disclose" in n


@dataclasses.dataclass(frozen=True)
class FieldSpec:
    """One concrete control that would satisfy a Question.

    `kind` is the engine-neutral vocabulary both fillers normalize into:
    "text" | "textarea" | "file" | "select" | "multi_select" | "hidden".
    `wire_name` is what goes on the wire for an HTTP form POST (Greenhouse);
    it is None for Ashby, which has no wire name because there is no form POST.
    """
    name: str
    kind: str
    wire_name: str | None = None
    options: tuple = ()                 # tuple[tuple[label, value]], select/multi_select only


@dataclasses.dataclass(frozen=True)
class Question:
    key: str                            # stable id: the native question id/label
    label: str
    required: bool
    fields: tuple = ()                  # tuple[FieldSpec, ...] -- alternatives, see module docstring
    description: str = ""
    sensitive: bool = False             # EEO/self-ID: decline-first, never inferred

    @property
    def primary(self) -> "FieldSpec | None":
        return self.fields[0] if self.fields else None


@dataclasses.dataclass(frozen=True)
class FormSchema:
    source: str                         # "greenhouse" | "ashby"
    questions: tuple = ()               # tuple[Question, ...]


@dataclasses.dataclass(frozen=True)
class FillStats:
    """What the acceptance test counts: not "did it run" but "how many of the
    real required fields got a committed value", per posting and summed."""
    total_required: int = 0
    filled_required: int = 0
    total_optional: int = 0
    filled_optional: int = 0
    needs_human: tuple = ()             # question keys that fell through to a human
    decline_selected: tuple = ()        # sensitive questions answered by declining

    @property
    def required_fill_rate(self) -> float:
        return 1.0 if self.total_required == 0 else self.filled_required / self.total_required

    def __add__(self, other: "FillStats") -> "FillStats":
        return FillStats(
            total_required=self.total_required + other.total_required,
            filled_required=self.filled_required + other.filled_required,
            total_optional=self.total_optional + other.total_optional,
            filled_optional=self.filled_optional + other.filled_optional,
            needs_human=self.needs_human + other.needs_human,
            decline_selected=self.decline_selected + other.decline_selected,
        )


def match_option(options, want) -> tuple | None:
    """The option (label, value) that a confirmed answer refers to, or None.

    Exact normalized match first, then a one-sided containment ONLY when it is
    unambiguous (exactly one option contains the normalized want-text, or vice
    versa) -- the same discipline `apply.answer_for` uses for free-text aliases:
    two plausible matches is a guess, not an answer, and returns None rather
    than picking one.
    """
    if want is None:
        return None
    w = normalize_label(str(want))
    if not w:
        return None
    opts = [(str(lbl), val) for lbl, val in options]
    for lbl, val in opts:
        if normalize_label(lbl) == w:
            return (lbl, val)
    contains = [(lbl, val) for lbl, val in opts
               if w in normalize_label(lbl) or normalize_label(lbl) in w]
    if len(contains) == 1:
        return contains[0]
    return None


# Topics self-ID law treats as sensitive, matched on the question LABEL. Used
# as a SECOND, label-based signal alongside whatever structural signal an ATS
# gives (Greenhouse's separate `demographic_questions` key; Ashby has none at
# all). Structural-only detection is not enough: a real posting (Airbnb,
# greenhouse:airbnb job 8376045, fetched 2026-12-05) puts its "Gender"
# question in the ORDINARY `questions` array, not `demographic_questions` --
# relying on the key alone would let a broad bank or a model answer it like
# any other select, which is exactly the fabricated self-ID answer the
# truthfulness rule exists to prevent. Erring toward over-flagging costs only
# the model fallback for a question wrongly caught by this net; a bank entry
# the human actually set still answers it (see each filler's `_fill_sensitive`
# / `_fill_one`).
EEO_LABEL_RE = re.compile(
    r"ethnicit|\brace\b|racial|\bgender\b|sexual orientation|\bpronoun"
    r"|disabilit|veteran|neurodivergent|which.*communit"
    r"|self.?identif|\bage\b.*(range|group)|what is your (current )?age",
    re.I)


def is_eeo_label(label: str) -> bool:
    return bool(EEO_LABEL_RE.search(str(label or "")))
