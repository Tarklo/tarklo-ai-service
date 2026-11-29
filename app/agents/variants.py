"""Number variants: change the values in a question and work out each new answer.

Every answer is re-checked in Python with the formula before it is returned; a variant whose
answer can't be checked, or doesn't match, is dropped with a reason.
"""

import math
import re

from pydantic import Field

from app.agents.common import Model, QuestionType, make_agent
from app.tools.math import MathError, compute, safe_eval

NAME = "variants"
DESCRIPTION = (
    "Makes number variants of a question: changes only the values, keeps the method, "
    "and works out each new answer exactly."
)


class Variable(Model):
    value: float = Field(description="The value in the original question")
    min: float | None = None
    max: float | None = None
    step: float | None = Field(None, description="Values must be a multiple of this, e.g. 1 or 0.5")
    precision: int | None = Field(None, ge=0, le=6, description="Decimal places for answers")
    unit: str = ""


class Input(Model):
    question_text: str = Field(description="The question, with the variable values as written")
    question_type: QuestionType = "nat"
    answer: str = Field(description="The original answer, e.g. '12.5' or the correct option text")
    variables: dict[str, Variable] = Field(
        default_factory=dict, description="Name → value and limits, e.g. {'u': {'value': 10}}"
    )
    answer_formula: str | None = Field(
        None, description="How the answer follows from the variables, e.g. 'u + a*t'"
    )
    options: list[str] = Field(default_factory=list, description="MCQ options, if any")
    count: int = Field(3, ge=1, le=10)


class Variant(Model):
    values: dict[str, float]
    text: str = Field(description="The question with the new values")
    answer: str
    formula: str = Field("", description="The expression used to get the answer")
    options: list[str] = Field(default_factory=list)
    answer_index: int | None = None
    checked: bool = Field(False, description="True once the answer was re-computed and matched")


class Output(Model):
    variants: list[Variant] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list, description="Why any variant was dropped")


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION, tools=[compute])


_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?")


def first_number(text: str) -> float | None:
    m = _NUMBER.search(text.replace(",", ""))
    return float(m.group()) if m else None


def close_enough(a: float, b: float, precision: int | None) -> bool:
    if precision is not None:
        return round(a, precision) == round(b, precision) or math.isclose(
            a, b, abs_tol=10**-precision
        )
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)


def check(inp: Input, out: Output) -> Output:
    """Keep only variants whose answer re-computes to the stated value within limits."""
    kept: list[Variant] = []
    dropped = list(out.dropped)
    precision = next((v.precision for v in inp.variables.values() if v.precision is not None), None)
    for i, v in enumerate(out.variants, 1):
        label = f"Variant {i}"
        formula = inp.answer_formula or v.formula
        if not formula:
            dropped.append(f"{label}: no formula to check the answer with")
            continue
        bad_limit = next(
            (
                name
                for name, var in inp.variables.items()
                if name in v.values
                and (
                    (var.min is not None and v.values[name] < var.min)
                    or (var.max is not None and v.values[name] > var.max)
                )
            ),
            None,
        )
        if bad_limit:
            dropped.append(f"{label}: {bad_limit} is outside its limits")
            continue
        missing = [n for n in inp.variables if n not in v.values]
        if missing:
            dropped.append(f"{label}: no value for {', '.join(missing)}")
            continue
        try:
            expected = safe_eval(formula, v.values)
        except MathError as e:
            dropped.append(f"{label}: couldn't work out the answer ({e})")
            continue
        stated_text = (
            v.options[v.answer_index] if v.options and v.answer_index is not None else v.answer
        )
        stated = first_number(stated_text)
        if stated is None or not close_enough(stated, expected, precision):
            dropped.append(f"{label}: answer {stated_text!r} doesn't match {expected:g}")
            continue
        kept.append(v.model_copy(update={"formula": formula, "checked": True}))
    return Output(variants=kept, dropped=dropped)
