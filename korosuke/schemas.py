from typing import Any, Literal

from pydantic import BaseModel, Field


class Candidate(BaseModel):
    intent: str
    score: float
    semantic: float
    lexical: float
    example: str


class IntentDecision(BaseModel):
    intent: str  # "unknown" when nothing fits
    confidence: float
    source: Literal["hybrid", "llm", "none"]
    candidates: list[Candidate] = Field(default_factory=list)


class OpenAppArgs(BaseModel):
    app: str | None = Field(None, description="App or website name the user wants opened; null if unclear")


class CalculateArgs(BaseModel):
    expression: str | None = Field(
        None, description="Python arithmetic expression (numbers, + - * / ** % parentheses, sqrt()); null if none"
    )


class Result(BaseModel):
    ok: bool
    message: str
    intent: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
