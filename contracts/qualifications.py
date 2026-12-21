"""서류 비교 표시용 계약. 에이전트의 MatchStatus나 승인 상태를 대체하지 않는다."""
from typing import Literal

from .event import Contract
from .state import RequirementLevel

Status = Literal["met", "partial", "unmet", "unknown"]
Gate = Literal["met", "unmet", "check", "none"]


class Finding(Contract):
    requirement_id: str
    text: str
    level: RequirementLevel
    status: Status
    source: Literal["resume", "portfolio", "commit"] | None = None
    quote: str | None = None
    url: str | None = None


class Assessment(Contract):
    gate: Gate
    required_met: int
    required_total: int
    preferred_percent: int | None
    findings: list[Finding]
