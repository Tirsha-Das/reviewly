"""The one shape every reviewer agent reports problems in."""

import hashlib
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Severity = Literal["critical", "high", "medium", "low", "info"]
SEVERITY_ORDER: dict[str, int] = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


class Finding(BaseModel):
    """One problem an agent found, at a file and line range. Shared by all agents."""

    agent: str  # "security"
    file: str
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    severity: Severity
    category: str  # e.g. "sql-injection", "hardcoded-secret"
    title: str
    explanation: str
    suggested_fix: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _end_not_before_start(self) -> "Finding":
        """Reject a range whose end comes before its start (LLMs sometimes swap them)."""
        if self.line_end < self.line_start:
            raise ValueError("line_end must be >= line_start")
        return self

    @property
    def short_id(self) -> str:
        """8 hex characters naming this finding, stable across runs (used in fix branch names)."""
        key = f"{self.agent}:{self.file}:{self.line_start}:{self.category}"
        return hashlib.sha256(key.encode()).hexdigest()[:8]


def rank(findings: list[Finding]) -> list[Finding]:
    """Most severe first; within a severity, most confident first."""
    return sorted(findings, key=lambda f: (SEVERITY_ORDER[f.severity], -f.confidence))
