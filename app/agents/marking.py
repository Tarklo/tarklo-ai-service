"""Marking suggester: which marking points each answer meets, a suggested mark and feedback.

The API takes a batch of answers to one question; each answer is a separate model call,
run concurrently up to MARKING_CONCURRENCY. The teacher always has the final say.
"""

from pydantic import Field

from app.agents.common import MarkingPoint, Model, make_agent

NAME = "marking"
DESCRIPTION = "Suggests marks for students' answers against the teacher's marking points."


class AnswerIn(Model):
    answer_id: str
    student_id: str = ""
    text: str = Field(description="The student's answer, as typed or transcribed")


class Input(Model):
    question_text: str
    max_marks: float = Field(gt=0)
    marking_points: list[MarkingPoint] = Field(default_factory=list)
    ideal_answer: str = ""
    keywords: list[str] = Field(default_factory=list)
    answers: list[AnswerIn] = Field(min_length=1, max_length=200)


class OneInput(Model):
    """What the model sees for one answer."""

    question_text: str
    max_marks: float
    marking_points: list[MarkingPoint]
    ideal_answer: str
    keywords: list[str]
    answer: str


class OneOutput(Model):
    met: list[int] = Field(
        default_factory=list, description="Indexes (from 0) of the marking points the answer meets"
    )
    suggested_mark: float = Field(ge=0)
    feedback: str = Field(description="One line for the student, under 25 words")
    confidence: str = Field("medium", description="low, medium or high")


class Suggestion(OneOutput):
    answer_id: str
    student_id: str = ""


class Output(Model):
    suggestions: list[Suggestion] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list, description="answerIds the model couldn't mark")


def build():
    return make_agent(NAME, NAME, OneOutput, DESCRIPTION)


def one_input(inp: Input, answer: AnswerIn) -> OneInput:
    return OneInput(
        question_text=inp.question_text,
        max_marks=inp.max_marks,
        marking_points=inp.marking_points,
        ideal_answer=inp.ideal_answer,
        keywords=inp.keywords,
        answer=answer.text,
    )


def settle(inp: Input, answer: AnswerIn, out: OneOutput) -> Suggestion:
    """Clamp to the question's marks; with marking points the mark follows the ticks."""
    met = sorted({i for i in out.met if 0 <= i < len(inp.marking_points)})
    mark = (
        sum(inp.marking_points[i].points for i in met) if inp.marking_points else out.suggested_mark
    )
    mark = max(0.0, min(inp.max_marks, mark))
    confidence = out.confidence if out.confidence in ("low", "medium", "high") else "medium"
    return Suggestion(
        answer_id=answer.answer_id,
        student_id=answer.student_id,
        met=met,
        suggested_mark=mark,
        feedback=out.feedback.strip(),
        confidence=confidence,
    )
