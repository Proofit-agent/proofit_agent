"""모의 지원함. 실제로 지원하지 않는다. 승인 검증을 마친 서버 코드만 쓴다."""
from typing import Protocol

from pydantic import BaseModel


class Submission(BaseModel):
    approval_id: str
    session_id: str
    user_id: str
    posting_id: str
    posting_version: int
    sentence: str


class Outbox(Protocol):
    def add(self, submission: Submission) -> None:
        """같은 approval_id를 여러 번 넣어도 1건만 남아야 한다."""


class MemoryOutbox:
    """서버를 끄면 사라진다. DB를 연결하면 바꾼다."""

    def __init__(self) -> None:
        self._items: dict[str, Submission] = {}

    def add(self, submission: Submission) -> None:
        self._items.setdefault(submission.approval_id, submission)

    def list(self, session_id: str) -> list[Submission]:
        return [s for s in self._items.values() if s.session_id == session_id]
