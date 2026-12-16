"""서버리스용 작업물 재평가 상태(#80). 프로세스가 끝나면 잠금은 풀리고 미완료 행은 남는다.

남은 행은 화면이 GET /works/reassess로 상태를 물을 때(works.install) 또는 cron(greenhouse)이 이어서 돌린다.
"""
import json
import logging

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.app import db
from backend.app.api.works import ReassessOut

log = logging.getLogger(__name__)
# 잠금을 쥔 연결이 끊기지 않고 멈춰도(인스턴스 정지) DB가 이 시간 뒤 끊어 잠금을 푼다. Pro 함수 최대 800초보다 길다
HOLD_MS = 15 * 60 * 1000
# 같은 세대를 이만큼 시작하고도 끝내지 못하면(인스턴스가 도중에 꺼짐) 실패로 끝낸다. 다시 돌릴 때마다 모델 비용이 든다
MAX_ATTEMPTS = 3


def hold(conn) -> None:
    """지금 트랜잭션이 쉬는 채로 HOLD_MS를 넘기면 DB가 연결을 끊게 한다. db._locked의 LOCK_HOLD와 같은 이유다."""
    conn.execute("select set_config('idle_in_transaction_session_timeout', %s, true)", (f"{HOLD_MS}ms",))


class PostgresJobs:
    """works._Jobs와 같은 약속을 DB로 지킨다. 세대 번호로 '도는 중 새 근거가 들어오면 한 번 더'를 표시한다."""

    resumable = True  # 상태 조회가 남은 작업을 이어서 돌려도 된다

    def __init__(self, connections, url):
        self.connections = connections
        self.url = url

    def start(self, key):
        with self.connections.connection() as conn:
            row = conn.execute("""
                insert into work_reassessments as j (session_id, user_id)
                select session_id, %s from sessions where session_id=%s and expires_at>now()
                on conflict (session_id, user_id) do update
                set generation=j.generation+1, running=true, failed=false, attempts=0,
                    results=case when j.running then j.results else '{}'::jsonb end
                returning generation
            """, (key[1], key[0])).fetchone()
            if not row:
                raise db.SessionGone()
        return True

    def status(self, key):
        with self.connections.connection() as conn:
            row = conn.execute("""
                select running, failed, results from work_reassessments
                where session_id=%s and user_id=%s
            """, key).fetchone()
        return ReassessOut(**(row or {}))

    def pending(self):
        with self.connections.connection() as conn:
            rows = conn.execute("""
                select session_id, user_id from work_reassessments join sessions using (session_id)
                where running and expires_at>now() order by session_id, user_id
            """).fetchall()
        return [(r["session_id"], r["user_id"]) for r in rows]

    def run(self, key, once):
        # 잠금과 결과 저장을 분리한다. 분석 중 새 근거가 들어오면 세대 번호가 바뀐다.
        while True:
            with psycopg.connect(self.url, row_factory=dict_row, connect_timeout=10) as lock:
                if not lock.execute("select pg_try_advisory_xact_lock(hashtextextended(%s, 80)) as ok",
                                    (json.dumps(key),)).fetchone()["ok"]:
                    return
                hold(lock)
                row = lock.execute("""
                    select generation, attempts from proofit_private.work_reassessments
                    join proofit_private.sessions using (session_id)
                    where session_id=%s and user_id=%s and running and expires_at>now()
                """, key).fetchone()
                if not row:
                    return
                with self.connections.connection() as conn:
                    # 시작 기록은 잠금 트랜잭션 밖에서 바로 남긴다. 도중에 꺼져도 횟수는 남는다
                    if row["attempts"] >= MAX_ATTEMPTS:
                        log.warning("작업물 재평가를 %d번 끝내지 못해 실패로 둡니다", row["attempts"])
                        conn.execute("""
                            update work_reassessments set running=false, failed=true
                            where session_id=%s and user_id=%s and generation=%s
                        """, (*key, row["generation"]))
                        return
                    conn.execute("""
                        update work_reassessments set attempts=attempts+1
                        where session_id=%s and user_id=%s and generation=%s
                    """, (*key, row["generation"]))
                try:
                    results = {k: v.model_dump(mode="json") for k, v in once().items()}
                    failed = False
                except Exception as error:
                    log.warning("작업물 재평가 실패 (%s)", type(error).__name__)
                    results, failed = {}, True
                with self.connections.connection() as conn:
                    conn.execute("""
                        update work_reassessments set results=results || %s, attempts=0,
                            running=generation<>%s, failed=(generation=%s and %s)
                        where session_id=%s and user_id=%s
                    """, (Jsonb(results), row["generation"], row["generation"], failed, *key))
            # 잠금을 푼 다음 확인해야 완료 직후 들어온 요청도 놓치지 않는다.
            if not self.status(key).running:
                return
