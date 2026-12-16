"""모의 지원함. 실제로 지원하지 않는다. 승인 검증을 마친 서버 코드만 쓴다."""
from typing import Protocol

from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field


class Submission(BaseModel):
    approval_id: str
    session_id: str = Field(exclude=True)  # 서버의 조회·저장용 쿠키 값은 응답에 담지 않는다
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

    def forget(self, session_id: str) -> None:
        """게스트 초기화. 그 세션의 제출 기록을 지운다."""
        self._items = {k: v for k, v in self._items.items() if v.session_id != session_id}


class PostgresOutbox:
    """proofit_private.submissions. 같은 approval_id는 처음 넣은 1건만 남는다. 서버를 다시 켜도 남는다."""

    def __init__(self, connections: ConnectionPool) -> None:
        self._connections = connections

    def add(self, submission: Submission) -> None:
        with self._connections.connection() as conn:
            conn.execute("insert into submissions (approval_id, session_id, user_id, posting_id, posting_version, "
                         "sentence) values (%s, %s, %s, %s, %s, %s) on conflict (approval_id) do nothing",
                         (submission.approval_id, submission.session_id, submission.user_id, submission.posting_id,
                          submission.posting_version, submission.sentence))

    def list(self, session_id: str) -> list[Submission]:
        with self._connections.connection() as conn:
            rows = conn.execute("select approval_id, session_id, user_id, posting_id, posting_version, sentence "
                                "from submissions where session_id = %s order by created_at, approval_id",
                                (session_id,)).fetchall()
        return [Submission(**row) for row in rows]
