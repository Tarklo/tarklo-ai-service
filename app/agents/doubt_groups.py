"""Doubt-group analyst: why a group of students stopped at the same place."""

from pydantic import Field

from app.agents.common import Model, make_agent

NAME = "doubt_groups"
DESCRIPTION = (
    "Reads a group of doubts on one question and explains where and why students get stuck."
)


class DoubtIn(Model):
    student_name: str
    text: str


class Input(Model):
    class_name: str
    assignment_title: str = ""
    question_text: str = ""
    doubts: list[DoubtIn] = Field(min_length=1, max_length=100)


class Theme(Model):
    label: str = Field(description="A few words, e.g. 'Sign of the focal length'")
    count: int = Field(ge=1)
    example: str = Field("", description="One short quote from a doubt")


class Output(Model):
    summary: str = Field(description="One or two sentences: where they stop and why")
    stuck_step: str = Field("", description="The exact step most students stop at")
    themes: list[Theme] = Field(default_factory=list)
    reteach: str = Field("", description="One concrete thing to re-teach in the next class")
    practice_topic: str = Field("", description="Topic for a short practice set, if one would help")


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION)
