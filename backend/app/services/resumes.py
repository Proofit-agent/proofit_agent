"""한 세션에 사용자가 직접 저장한 최신 이력서 한 부. app의 guest 작업공간 전용."""
from dataclasses import dataclass, field
from uuid import uuid4

from psycopg.types.json import Jsonb


@dataclass
class SavedResume:
    revision: str
    body: str
    reports: dict = field(default_factory=dict)


class Resumes:
    """쓰기와 삭제는 session_guard 안에서 한다. 오래된 분석은 revision이 바뀌면 쓰지 않는다."""

    def __init__(self, pool, memory=None):
        self.pool = pool
        self.memory = memory

    def get(self, session):
        if not self.pool:
            return self.memory.get(session)
        with self.pool.connection() as conn:
            row = conn.execute("select revision::text, body, reports from saved_resumes where session_id=%s",
                               (session,)).fetchone()
        return SavedResume(**row) if row else None

    def save(self, session, body, previous):
        current = self.get(session)
        if (current.revision if current else None) != previous:
            raise ValueError("다른 탭에서 이력서를 변경했어요. 다시 불러와 주세요.")
        if current and current.body == body:
            return current, False
        item = SavedResume(str(uuid4()), body) if body else None
        if not self.pool:
            if item:
                self.memory[session] = item
            else:
                self.memory.pop(session, None)
        else:
            with self.pool.connection() as conn:
                if item:
                    conn.execute("""
                        insert into saved_resumes(session_id, revision, body) values (%s,%s,%s)
                        on conflict(session_id) do update set revision=excluded.revision, body=excluded.body,
                            reports='{}', refreshed_at=null
                    """, (session, item.revision, body))
                else:
                    conn.execute("delete from saved_resumes where session_id=%s", (session,))
        return item, True
