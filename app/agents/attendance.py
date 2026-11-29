"""Attendance parser: match what the teacher said to the class roster."""

from typing import Literal

from pydantic import Field

from app.agents.common import Model, make_agent

NAME = "attendance"
DESCRIPTION = "Turns a spoken attendance transcript into present, absent and unsure students."


class RosterEntry(Model):
    student_id: str
    name: str
    roll: str = ""


class Input(Model):
    transcript: str = Field(
        description="What the teacher said, e.g. 'sab present hain except Riya'"
    )
    roster: list[RosterEntry] = Field(min_length=1)
    default_status: Literal["present", "absent", "none"] = Field(
        "none", description="Status for students not mentioned, if the teacher didn't say"
    )


class Unsure(Model):
    heard: str = Field(description="The name or roll number as heard")
    candidates: list[str] = Field(default_factory=list, description="studentIds it might be")


class Output(Model):
    present: list[str] = Field(default_factory=list, description="studentIds")
    absent: list[str] = Field(default_factory=list, description="studentIds")
    unsure: list[Unsure] = Field(default_factory=list)
    unmentioned: list[str] = Field(default_factory=list, description="studentIds not placed")


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION)


def check(inp: Input, out: Output) -> Output:
    """Only roster ids, each student once (absent wins over present).

    Students not placed and not a possible match for an unsure name get the default status,
    or are listed as unmentioned.
    """
    ids = [r.student_id for r in inp.roster]
    known = set(ids)
    absent = [i for i in dict.fromkeys(out.absent) if i in known]
    present = [i for i in dict.fromkeys(out.present) if i in known and i not in absent]
    placed = set(absent) | set(present)
    unsure = [
        u.model_copy(
            update={"candidates": [c for c in u.candidates if c in known and c not in placed]}
        )
        for u in out.unsure
    ]
    maybe = {c for u in unsure for c in u.candidates}
    rest = [i for i in ids if i not in placed and i not in maybe]
    if inp.default_status == "present":
        present += rest
        rest = []
    elif inp.default_status == "absent":
        absent += rest
        rest = []
    return Output(present=present, absent=absent, unsure=unsure, unmentioned=rest)
