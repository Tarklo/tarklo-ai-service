"""Notes: nudges to students and notes to parents, from facts the server gives."""

from typing import Literal

from pydantic import Field

from app.agents.common import Language, Model, make_agent

NAME = "notes"
DESCRIPTION = "Writes a short nudge to a student or a note to a parent from given facts."


class Input(Model):
    kind: Literal["nudge", "reminder", "parent_note"]
    student_name: str = ""
    class_name: str = ""
    teacher_name: str = ""
    facts: list[str] = Field(
        default_factory=list, description="What to say, e.g. 'Refraction test due Friday'"
    )
    language: Language = "en"
    channel: Literal["app", "sms", "whatsapp"] = "app"


class Output(Model):
    text: str
    subject: str = Field("", description="A short title, for app notifications")


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION)
