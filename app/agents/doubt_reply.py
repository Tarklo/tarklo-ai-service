"""Doubt reply drafter: a reply the teacher can edit and send to a student's doubt."""

from pydantic import Field

from app.agents.common import ChatLine, Language, Model, make_agent

NAME = "doubt_reply"
DESCRIPTION = "Drafts the teacher's reply to a student's doubt, ready to edit and send."


class Input(Model):
    student_name: str
    doubt_text: str
    question_text: str = Field("", description="The assignment question the doubt is about, if any")
    student_answer: str = ""
    ideal_answer: str = ""
    thread: list[ChatLine] = Field(
        default_factory=list, description="Earlier messages, oldest first"
    )
    language: Language | None = Field(
        None, description="Reply language; default: match the student"
    )


class Output(Model):
    reply: str = Field(description="The draft reply, in the teacher's voice")
    suggests_practice: bool = Field(
        False, description="True if a short practice set would help more than a reply"
    )


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION)
