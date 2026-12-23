"""한 세션에 사용자가 직접 저장한 최신 이력서 한 부. app의 guest 작업공간 전용."""
from dataclasses import dataclass, field
from uuid import uuid4

from psycopg.types.json import Jsonb


@dataclass
class SavedResume:
    revision: str
    body: str
    reports: dict = field(default_factory=dict)
    file_name: str | None = None  # 글을 읽어 온 파일의 이름. 원본 파일은 저장하지 않는다


class Resumes:
    """쓰기와 삭제는 session_guard 안에서 한다. 오래된 분석은 revision이 바뀌면 쓰지 않는다."""

    def __init__(self, pool, memory=None):
        self.pool = pool
        self.memory = memory

    def revision(self, session):
        if not self.pool:
            item = self.memory.get(session)
            return item.revision if item else None
        with self.pool.connection() as conn:
            row = conn.execute("select revision::text from saved_resumes where session_id=%s",
                               (session,)).fetchone()
        return row["revision"] if row else None

    def get(self, session):
        if not self.pool:
            return self.memory.get(session)
        with self.pool.connection() as conn:
            row = conn.execute("select revision::text, body, reports, file_name from saved_resumes where session_id=%s",
                               (session,)).fetchone()
        return SavedResume(**row) if row else None

    def save(self, session, body, previous, file_name=None):
        current = self.get(session)
        if (current.revision if current else None) != previous:
            raise ValueError("다른 탭에서 이력서를 변경했어요. 다시 불러와 주세요.")
        if current and current.body == body:
            if current.file_name != file_name:  # 글이 같으면 다시 비교하지 않고 이름만 바꾼다
                current.file_name = file_name
                if self.pool:
                    with self.pool.connection() as conn:
                        conn.execute("update saved_resumes set file_name=%s where session_id=%s", (file_name, session))
            return current, False
        item = SavedResume(str(uuid4()), body, file_name=file_name) if body else None
        if item and current:
            item.reports = {key: {"previous": report.get("summary") or report.get("previous")}
                            for key, report in current.reports.items()}
        if not self.pool:
            if item:
                self.memory[session] = item
            else:
                self.memory.pop(session, None)
        else:
            with self.pool.connection() as conn:
                if item:
                    conn.execute("""
                        insert into saved_resumes(session_id, revision, body, reports, file_name, check_requested_at)
                        values (%s,%s,%s,%s,%s,now())
                        on conflict(session_id) do update set revision=excluded.revision, body=excluded.body,
                            reports=excluded.reports, file_name=excluded.file_name, refreshed_at=null, check_requested_at=now()
                    """, (session, item.revision, body, Jsonb(item.reports), file_name))
                else:
                    conn.execute("delete from saved_resumes where session_id=%s", (session,))
        return item, True

    def enqueue_checks(self, sessions):
        if not self.pool:
            return []
        with self.pool.connection() as conn:
            # 나중에 들어온 요청을 이전 작업의 finish_check가 지우지 않게 한다.
            return conn.execute("update saved_resumes set check_requested_at=clock_timestamp() "
                                "where session_id=any(%s) returning session_id, revision, check_requested_at",
                                (sessions,)).fetchall()

    def pending_checks(self, limit):
        with self.pool.connection() as conn:
            # 만료된 세션은 재비교가 매번 SessionGone으로 끝나 대기열을 차지하므로 고르지 않는다(#137 리뷰)
            return conn.execute("select r.session_id, r.revision, r.check_requested_at from saved_resumes r "
                                "join sessions s using (session_id) "
                                "where r.check_requested_at is not null and s.expires_at > now() "
                                "order by r.check_requested_at, r.session_id limit %s", (limit,)).fetchall()

    def finish_check(self, row, complete):
        with self.pool.connection() as conn:
            conn.execute("update saved_resumes set check_requested_at=case when %s then null else now() end "
                         "where session_id=%s and revision=%s and check_requested_at=%s",
                         (bool(complete), row["session_id"], row["revision"], row["check_requested_at"]))

    def publish(self, session, revision, reports):
        if self.pool:
            with self.pool.connection() as conn:
                conn.execute("update saved_resumes set reports=%s, refreshed_at=now() "
                             "where session_id=%s and revision=%s", (Jsonb(reports), session, revision))
        elif (item := self.get(session)) and item.revision == revision:
            item.reports = reports
