"""Question splitter: break a long question into parts with marks for each."""

from pydantic import Field

from app.agents.common import Model, QuestionType, make_agent

NAME = "splitter"
DESCRIPTION = (
    "Splits a long question into parts (a), (b), (c) with marks and marking points for each."
)


class Input(Model):
    question_text: str
    total_points: float = Field(gt=0)
    question_type: QuestionType = "subjective"
    ideal_answer: str = ""
    marking_points: list[str] = Field(default_factory=list)
    max_parts: int = Field(4, ge=2, le=8)


class Part(Model):
    label: str = Field(description="'a', 'b', 'c' …")
    text: str
    points: float = Field(ge=0)
    type: QuestionType = "subjective"
    answer: str = Field("", description="Expected answer or key result for this part")
    marking_points: list[str] = Field(default_factory=list)


class Output(Model):
    parts: list[Part] = Field(default_factory=list)
    points_match: bool = Field(True, description="Do the parts' marks add up to the total?")
    note: str = ""


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION)


def check(inp: Input, out: Output) -> Output:
    total = round(sum(p.points for p in out.parts), 2)
    return out.model_copy(update={"points_match": total == round(inp.total_points, 2)})
