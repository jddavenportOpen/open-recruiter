"""Types shared between loop.py and its callers (the bake-off harness, and eventually Railgun's agent
rail, PRD 6's anti-drift direction). Plain dataclasses, no behavior -- behavior lives in loop.py so this
file stays something a caller can import without pulling in providers.py's network code."""
from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True)
class FormField:
    """One question on a form, in the shape `answer_for` already could not resolve. `id` is the index the
    model is asked to answer by (stable within one fill_step call, not across calls)."""
    id: int
    label: str
    kind: str = "text"                 # "text" | "textarea" | "select" | "multi_select" | "boolean"
    options: tuple = ()
    required: bool = True


@dataclasses.dataclass(frozen=True)
class FillOutcome:
    """What the loop decided for one field. `origin` is "model" (answered and verified), "parked" (the
    model answered but verification refused it, or the model itself asked to park), or "blank" (the model
    left it with nothing to say). A parked field is NEVER typed into a form -- NEEDS_HUMAN in apply.py's
    vocabulary."""
    field_id: int
    label: str
    origin: str
    value: object = None
    trace: str = ""                    # why this value is believed true (a quote, a placeholder note, ...)
    park_reason: str = ""


@dataclasses.dataclass
class StepResult:
    """The full accounting for one fill_step call: every field's outcome plus what it cost, so a bake-off
    can report fill completeness, truthfulness, tokens, $, and turns in one place."""
    outcomes: list = dataclasses.field(default_factory=list)   # list[FillOutcome]
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    context_tokens: int = 0             # the rendered prompt's size on turn 1 (the budget check's input)
    model: str = ""
    truncated: tuple = ()               # what was cut to fit CONTEXT_BUDGET_TOKENS, if anything
    error: str = ""                     # set when the whole step failed (no provider answer at all)

    def filled(self) -> list:
        return [o for o in self.outcomes if o.origin == "model"]

    def parked(self) -> list:
        return [o for o in self.outcomes if o.origin != "model"]
