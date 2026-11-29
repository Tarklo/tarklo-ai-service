"""Report narrator: the short written insight on class, chapter and student reports."""

from typing import Any, Literal

from pydantic import Field

from app.agents.common import Model, make_agent

NAME = "report_narrator"
DESCRIPTION = (
    "Writes a short, honest reading of a class, chapter or student report from its numbers."
)


class Input(Model):
    scope: Literal["class", "chapter", "student"]
    name: str = Field(description="Class, chapter or student name")
    data: dict[str, Any] = Field(
        description="The report's numbers as the server computed them: averages, trend, chapters, "
        "weak marking points, recent work"
    )


class Output(Model):
    headline: str = Field(description="One sentence, the most useful thing to know")
    points: list[str] = Field(default_factory=list, description="Up to 3 short supporting points")
    next_step: str = Field("", description="One thing the teacher could do next")


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION)
