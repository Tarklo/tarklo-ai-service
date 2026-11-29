"""Upload extractor: read a PDF or photo of a question paper and return draft questions."""

import base64
import binascii

from google.genai import types
from pydantic import Field, field_validator

from app.agents.common import Difficulty, Model, QuestionType, make_agent

NAME = "extractor"
DESCRIPTION = "Reads a PDF or photo of questions and returns them as editable draft questions."
MIME_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/heic"}


class Input(Model):
    file_base64: str = Field(description="The file, base64-encoded")
    mime_type: str = Field(description="application/pdf, image/png, image/jpeg, image/webp")
    file_name: str = ""
    subject: str = ""
    hint: str = Field("", description="Anything the teacher said about the file")

    @field_validator("mime_type")
    @classmethod
    def _mime(cls, v: str) -> str:
        if v not in MIME_TYPES:
            raise ValueError(f"unsupported file type {v}")
        return v

    @field_validator("file_base64")
    @classmethod
    def _b64(cls, v: str) -> str:
        try:
            base64.b64decode(v, validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError("file_base64 is not valid base64") from e
        return v


class DraftQuestion(Model):
    type: QuestionType
    text: str
    points: float | None = None
    options: list[str] = Field(default_factory=list)
    answer_index: int | None = None
    answer_indices: list[int] = Field(default_factory=list)
    answer: str = Field("", description="Answer if printed in the file, else empty")
    ideal_answer: str = ""
    difficulty: Difficulty | None = None
    page: int | None = None
    confidence: str = Field("medium", description="low when the text was hard to read")


class Output(Model):
    questions: list[DraftQuestion] = Field(default_factory=list)
    notes: str = Field("", description="Anything skipped or unclear")


def build():
    return make_agent(NAME, NAME, Output, DESCRIPTION)


def attachment(inp: Input) -> list[types.Part]:
    return [types.Part.from_bytes(data=base64.b64decode(inp.file_base64), mime_type=inp.mime_type)]


def message_text(inp: Input) -> str:
    """Everything but the file, which goes as an attachment."""
    return inp.model_dump_json(by_alias=True, exclude={"file_base64"})
