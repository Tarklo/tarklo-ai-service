"""Shared pieces for the standalone agents."""

from typing import Any, Literal

from google.adk import Agent
from pydantic import BaseModel, ConfigDict, Field

from app.prompts import prompt
from app.providers import text_model

QuestionType = Literal["mcq", "msq", "nat", "subjective", "fill_blank", "match", "ordering"]
Difficulty = Literal["easy", "medium", "hard"]
Language = Literal["en", "hi", "hinglish"]


class Model(BaseModel):
    """Base for agent inputs and outputs: camelCase on the wire, snake_case in Python."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=lambda s: s.split("_")[0] + "".join(w.title() for w in s.split("_")[1:]),
    )


class ChatLine(Model):
    role: Literal["student", "teacher"]
    text: str


class MarkingPoint(Model):
    description: str = Field(description="What a full answer must show, e.g. 'States Snell's law'")
    points: float = Field(ge=0, description="Marks this point is worth")


def make_agent(
    name: str,
    role: str,
    output: type[BaseModel],
    description: str,
    tools: list[Any] | None = None,
) -> Agent:
    """A single-turn agent with a structured output, using the role's text model."""
    return Agent(
        name=name,
        model=text_model(role),
        instruction=prompt(f"agents/{name}"),
        description=description,
        output_schema=output,
        mode="single_turn",
        tools=tools or [],
    )
