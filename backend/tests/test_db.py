"""S10: Supabase PostgreSQL에 저장한 상태로 재시작 복구, 세션 분리, 대화별 잠금을 확인한다.

TEST_DATABASE_URL이 있어야 돈다(CI는 postgres 서비스 컨테이너를 쓴다). 테스트마다 proofit_private 스키마를
지우고 supabase/migrations를 다시 적용하므로, 지워도 되는 로컬 DB(localhost)만 받는다.
"""
import os
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from backend.app.agents.fake import FAKE_AGENTS, example_event
from backend.tests import test_orchestrator as base
from contracts import ApprovalRequest, ApprovalStatus, Evidence, EvidenceKind

URL = os.environ.get("TEST_DATABASE_URL", "")
LOCAL = urlsplit(URL).hostname in ("localhost", "127.0.0.1", "::1")
MIGRATIONS = sorted((Path(__file__).resolve().parents[2] / "supabase" / "migrations").glob("*.sql"))
TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "sessions", "submissions", "profiles")
JOB = base.JOB

if URL and LOCAL:
    import psycopg

    from backend.app import db
    from backend.app.graph.orchestrator import ApprovalError, Orchestrator
    from backend.app.services.outbox import PostgresOutbox
    from backend.app.services.profiles import PostgresProfiles


def setUpModule():
    if not URL:
        raise unittest.SkipTest("TEST_DATABASE_URL이 없어 PostgreSQL 테스트를 건너뛴다.")
    if not LOCAL:
        raise unittest.SkipTest("TEST_DATABASE_URL은 지워도 되는 localhost DB만 받는다.")
    with psycopg.connect(URL, autocommit=True) as conn:
        conn.execute("drop schema if exists proofit_private cascade")
        for path in MIGRATIONS:
            conn.execute(path.read_text(encoding="utf-8"))
    global POOL
    POOL = db.pool(URL)


def tearDownModule():
    if "POOL" in globals():
        POOL.close()


def clear():
    with POOL.connection() as conn:
        conn.execute("truncate " + ", ".join(TABLES))


def count(table: str, where: str = "true", params=()) -> int:
    with POOL.connection() as conn:
        return conn.execute(f"select count(*) as n from {table} where {where}", params).fetchone()["n"]


class PostgresOrchestratorTest(base.OrchestratorTest):
    """총괄 테스트 전체를 PostgreSQL 체크포인터와 모의 지원함으로 다시 돌린다."""

    def setUp(self):
        clear()
        self.outbox, self.saver = PostgresOutbox(POOL), db.checkpointer(POOL)
        self.app = self.make()

    def test_expected_failure_on_first_event_leaves_no_rows(self):
        """첫 사건이 실패하면 delete_thread로 대화의 체크포인트가 모두 지워진다."""
        self.app = self.make(posting=base.fail)
        self.app.handle(example_event("e1", "A", JOB, 2))
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            self.assertEqual(count(table), 0, table)


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        clear()

    def orchestrator(self, connections, **agents):
        return db.LockedOrchestrator(Orchestrator(replace(FAKE_AGENTS, **agents), PostgresOutbox(connections),
                                                  db.checkpointer(connections)), connections)

    def test_migration_matches_the_package(self):
        """마이그레이션이 만든 체크포인트 테이블이 설치된 패키지의 단계와 같다. 다르면 마이그레이션을 더한다."""
        from langgraph.checkpoint.postgres.base import BasePostgresSaver

        self.assertEqual(count("checkpoint_migrations"), len(BasePostgresSaver.MIGRATIONS))
        db.checkpointer(POOL)
        self.assertEqual(count("checkpoint_migrations"), len(BasePostgresSaver.MIGRATIONS))

    def test_every_table_has_row_level_security(self):
        with POOL.connection() as conn:
            rows = conn.execute("select relname, relrowsecurity from pg_class c join pg_namespace n "
                                "on n.oid = c.relnamespace where nspname = 'proofit_private' and relkind = 'r'").fetchall()
        self.assertTrue(rows)
        self.assertEqual([r["relname"] for r in rows if not r["relrowsecurity"]], [])

    def test_restart_with_new_connections(self):
        """S10: 연결과 저장소를 모두 새로 만들어도 같은 세션에서 승인 대기가 이어지고, 다른 세션은 볼 수 없다."""
        first = db.pool(URL, max_size=3)
        self.orchestrator(first).handle(example_event("e1", "A", JOB, 2))
        approval = self.orchestrator(first).state("session-1", "A", JOB)["approval"]
        first.close()

        second = db.pool(URL, max_size=3)
        self.addCleanup(second.close)
        app, outbox = self.orchestrator(second), PostgresOutbox(second)
        self.assertEqual(app.state("session-1", "A", JOB)["approval"].status, ApprovalStatus.PENDING)
        self.assertIsNone(app.state("session-2", "A", JOB))
        request = ApprovalRequest(approval_id=approval.approval_id, document_hash=approval.document_hash, approve=True)
        with self.assertRaises(ApprovalError):
            app.answer("session-2", "A", JOB, request)
        self.assertEqual(app.answer("session-1", "A", JOB, request).status, ApprovalStatus.APPROVED)
        self.assertEqual(app.answer("session-1", "A", JOB, request).status, ApprovalStatus.APPROVED)
        self.assertEqual(len(outbox.list("session-1")), 1)
        self.assertEqual(outbox.list("session-2"), [])

    def test_same_conversation_runs_one_at_a_time(self):
        """같은 대화의 사건 두 개는 하나씩, 다른 대화는 함께 처리한다."""
        active, peak, guard = [0], [0], threading.Lock()

        def slow_posting(state):
            with guard:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.4)
            with guard:
                active[0] -= 1
            return FAKE_AGENTS.posting(state)

        def run(events):
            active[0] = peak[0] = 0
            app = self.orchestrator(POOL, posting=slow_posting)
            threads = [threading.Thread(target=app.handle, args=(e,)) for e in events]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            return peak[0]

        self.assertEqual(run([example_event("e1", "A", JOB, 2), example_event("e2", "A", JOB, 3)]), 1)
        self.assertEqual(run([example_event("e3", "A", JOB, 2, session_id="session-2"),
                              example_event("e4", "A", JOB, 2, session_id="session-3")]), 2)

    def test_profiles_are_kept_per_session(self):
        profiles = PostgresProfiles(POOL)
        item = Evidence(evidence_id="c1", version="v1", kind=EvidenceKind.COMMIT, author_id="me", title="커밋",
                        excerpt="feat: 청킹", location="커밋 메시지")
        self.assertEqual(profiles.add_evidence("session-1", "A", [item]), ["c1"])
        self.assertEqual(profiles.add_evidence("session-1", "A", [item]), [])
        self.assertEqual(profiles.add_evidence("session-1", "A", [item.model_copy(update={"version": "v2"})]), ["c1"])
        self.assertEqual([e.version for e in profiles.get("session-1", "A").evidence], ["v2"])
        self.assertEqual(profiles.get("session-2", "A").evidence, [])

    def test_delete_session_removes_only_that_session(self):
        app, profiles = self.orchestrator(POOL), PostgresProfiles(POOL)
        for session in ("session-1", "session-2"):
            app.handle(example_event("e1", "A", JOB, 2, session_id=session))
            profiles.add_evidence(session, "A", [Evidence(evidence_id="c1", version="v1", kind=EvidenceKind.COMMIT,
                                                          author_id="me", title="t", excerpt="x", location="l")])
            approval = app.state(session, "A", JOB)["approval"]
            app.answer(session, "A", JOB, ApprovalRequest(approval_id=approval.approval_id,
                                                          document_hash=approval.document_hash, approve=True))
            with POOL.connection() as conn:
                conn.execute("insert into sessions (session_id) values (%s)", (session,))
        db.delete_session(POOL, "session-1")
        self.assertIsNone(app.state("session-1", "A", JOB))
        self.assertIsNotNone(app.state("session-2", "A", JOB))
        for table in ("submissions", "profiles", "sessions"):
            self.assertEqual(count(table, "session_id = %s", ("session-1",)), 0, table)
            self.assertEqual(count(table, "session_id = %s", ("session-2",)), 1, table)
        self.assertEqual(count("checkpoints", "thread_id like %s", ('["session-1",%',)), 0)


if __name__ == "__main__":
    unittest.main()
