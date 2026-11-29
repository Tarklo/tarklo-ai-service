"""Mistake explainer: where a student lost marks and how to get them back."""

from pydantic import Field

from app.agents.common import Language, Model, make_agent

NAME = "mistakes"
DESCRIPTION = (
    "Explains to a student where their marks went on a marked piece of work and how to fix it."
)


class MarkedQuestion(Model):
    number: str = Field(description="As shown to the student, e.g. '3' or '3b'")
    text: str
    max_marks: float
    marks: float
    student_answer: str = ""
    ideal_answer: str = ""
    missed_points: list[str] = Field(
        default_factory=list, description="Marking points the teacher didn't tick"
    )
    teacher_feedback: str = ""


class Input(Model):
    student_name: str = ""
    subject: str = ""
    questions: list[MarkedQuestion] = Field(min_length=1)
    language: Language = "en"


class Item(Model):
    number: str
    lost: float
    why: str = Field(description="What was missing, in one sentence")
    fix: str = Field(description="What to do next time, in one sentence")


class Output(Model):
    summary: str = Field(description="One encouraging sentence on where the marks went")
    items: list[Item] = Field(default_factory=list)
    focus: str = Field("", description="The one habit or topic that would win back most marks")


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION)


def check(inp: Input, out: Output) -> Output:
    """Only questions that actually lost marks, with the real number lost."""
    lost = {q.number: q.max_marks - q.marks for q in inp.questions if q.marks < q.max_marks}
    items = [i.model_copy(update={"lost": lost[i.number]}) for i in out.items if i.number in lost]
    return out.model_copy(update={"items": items})
