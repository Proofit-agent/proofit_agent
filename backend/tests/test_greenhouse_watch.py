"""S02·03·10. 실제 PostgreSQL과 총괄을 사용하고 외부 보드와 모델은 대체한다."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx

from backend.app import db
from backend.app.agents.base import AgentFailure
from backend.app.agents.experience import experience_agent
from backend.app.agents.fake import FAKE_AGENTS
from backend.app.graph.orchestrator import Orchestrator
from backend.app.graph.reassessment import reassessment_agent
from backend.app.services.greenhouse_sync import sync_posting
from backend.app.services.greenhouse_watch import GreenhouseWatch, collect
from backend.app.services.profiles import PostgresProfiles, Profile
from backend.app.tools.greenhouse import GreenhousePosting
from backend.tests import test_db
from contracts import ApprovalRequest, ApprovalStatus, Decision, Evidence, EvidenceKind, Requirement

SOURCE = GreenhousePosting("sample", 10, "Example", "Analyst", "https://example.org/job",
                           "우대 설문 분석", None, datetime(2026, 12, 16, tzinfo=timezone.utc))
KEY = SOURCE.posting_id


def extract(text, previous):
    return [Requirement(requirement_id="survey", text="설문 분석",
                        level="required" if "필수" in text else "preferred")]


@unittest.skipUnless(test_db.URL and test_db.LOCAL, "로컬 PostgreSQL 필요")
class WatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_db.setUpModule()
        cls.addClassCleanup(test_db.tearDownModule)

    def setUp(self):
        test_db.clear()
        self.profiles = PostgresProfiles(test_db.POOL)
        self.agents = replace(FAKE_AGENTS, experience=experience_agent(self.profiles),
                              fit=reassessment_agent(self.profiles, {"survey": ["응답 집계"]}))
        self.watch = GreenhouseWatch(test_db.POOL, test_db.LOCKS, self.agents)
        with test_db.POOL.connection() as conn:
            conn.execute("insert into sessions(session_id,expires_at) values "
                         "('first',now()+interval '1 day'),('second',now()+interval '1 day')")
        evidence = Evidence(evidence_id="own", version="1", kind=EvidenceKind.COMMIT, author_id="me",
                            title="설문", excerpt="응답 집계", location="survey.py:1")
        self.profiles.put("first", "A", Profile(evidence=[evidence], confirmed_author_ids=["me"]))
        self.sync(SOURCE)

    def sync(self, source):
        import psycopg
        with psycopg.connect(test_db.URL, autocommit=True) as conn:
            return sync_posting(conn, source, extract)

    def save(self, session="first", user="A"):
        result = self.watch.evaluate(session, user, KEY, save=True)
        self.assertEqual(result.decision, Decision.HOLD)

    def test_collect_and_deliver_only_to_matching_subscriber(self):
        self.save()
        self.save("second")
        self.save(user="B")
        self.assertEqual(self.watch.alerts("first", "A"), [])
        row = dict(id=10, title="Analyst", company_name="Example", absolute_url=SOURCE.url,
                   content="필수 설문 분석", updated_at="2026-12-17T00:00:00Z")
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"jobs": [row]}))
        with httpx.Client(transport=transport) as client, patch(
                "backend.app.services.greenhouse_watch.sync_posting",
                side_effect=lambda conn, source: sync_posting(conn, source, extract)):
            self.assertEqual(collect(test_db.URL, client, []), 0)
            self.assertEqual(collect(test_db.URL, client, []), 0)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(lambda _: self.watch.pending(), range(2))), [0, 0])
        [alert] = self.watch.alerts("first", "A")
        self.assertEqual(alert["version"], 2)
        self.assertIsNone(alert["read_at"])
        self.assertNotIn("session_id", alert)
        self.assertEqual(self.watch.alerts("second", "A"), [])
        self.assertEqual(self.watch.alerts("first", "B"), [])
        self.assertEqual(test_db.count("greenhouse_watches", "evaluated_version=2"), 3)
        self.assertFalse(self.watch.read("second", "A", alert["id"]))
        self.assertFalse(self.watch.read("first", "B", alert["id"]))
        self.assertTrue(self.watch.read("first", "A", alert["id"]))
        again = GreenhouseWatch(test_db.POOL, test_db.LOCKS, self.agents)
        self.assertIsNotNone(again.alerts("first", "A")[0]["read_at"])
        self.assertIsNone(again.evaluate("first", "A", KEY, save=True))
        self.sync(replace(SOURCE, raw_text="필수 설문 분석 · 회사 소개 변경", updated_at=None))
        self.assertEqual(again.pending(), 0)
        self.assertEqual(len(again.alerts("first", "A")), 1)
        db.delete_session(test_db.POOL, test_db.LOCKS, "first")
        self.assertEqual(test_db.count("greenhouse_alerts"), 0)
        self.assertEqual(test_db.count("greenhouse_watches"), 1)

    def test_stale_until_new_version_is_evaluated(self):
        """P1: 새 버전을 수집한 뒤 재평가 전에는 이전 버전 승인을 막고, 재평가가 끝나면 그 승인은 무효다."""
        self.save()
        self.assertFalse(self.watch.stale("first", "A", KEY))
        self.sync(replace(SOURCE, raw_text="필수 설문 분석"))
        self.assertEqual(self.watch.pending(), 0)
        graph = Orchestrator(self.agents, self.watch.outbox, self.watch.saver)
        approval = graph.state("first", "A", KEY)["approval"]
        self.assertEqual((approval.status, approval.posting_version), (ApprovalStatus.PENDING, 2))
        self.assertFalse(self.watch.stale("first", "A", KEY))
        self.sync(replace(SOURCE, raw_text="우대 설문 분석 · 요건 수준 변경"))  # 요건 수준이 바뀐 V3
        self.assertTrue(self.watch.stale("first", "A", KEY))
        self.assertFalse(self.watch.stale("second", "A", KEY))  # 저장하지 않은 대화는 막을 승인이 없다
        self.assertFalse(self.watch.stale("first", "A", "manual-job"))
        self.watch.evaluate("first", "A", KEY)
        self.assertFalse(self.watch.stale("first", "A", KEY))
        request = ApprovalRequest(approval_id=approval.approval_id, document_hash=approval.document_hash, approve=True)
        self.assertEqual(graph.answer("first", "A", KEY, request).status, ApprovalStatus.INVALIDATED)
        self.assertEqual(self.watch.outbox.list("first"), [])

    def test_failure_retries_without_new_source_change(self):
        self.save()
        self.save("second")
        self.sync(replace(SOURCE, raw_text="필수 설문 분석"))

        def fail(state):
            raise AgentFailure("일시적 실패")

        broken = GreenhouseWatch(test_db.POOL, test_db.LOCKS, replace(self.agents, strategy=fail))
        self.assertEqual(broken.pending(), 1)
        self.assertEqual(test_db.count("greenhouse_watches", "evaluated_version=2"), 1)
        self.assertEqual(self.watch.pending(), 0)
        self.assertEqual(test_db.count("greenhouse_alerts"), 1)
        # 체크포인트 직후 알림 쓰기가 취소된 상태를 재현한다.
        with test_db.POOL.connection() as conn:
            conn.execute("delete from greenhouse_alerts")
            conn.execute("update greenhouse_watches set evaluated_version=1 where session_id='first'")
        self.assertEqual(broken.pending(), 0)
        self.assertEqual(test_db.count("greenhouse_alerts"), 1)

    def test_recover_saved_conversation_before_first_poll(self):
        self.save()
        with test_db.POOL.connection() as conn:
            conn.execute("delete from greenhouse_watches")
        self.sync(replace(SOURCE, raw_text="필수 설문 분석"))
        self.watch.recover()
        self.watch.recover()
        self.assertEqual(self.watch.pending(), 0)
        self.assertEqual(test_db.count("greenhouse_alerts"), 1)

    def test_expired_and_closed(self):
        self.save()
        with test_db.POOL.connection() as conn:
            conn.execute("update sessions set expires_at=now() where session_id='second'")
        with self.assertRaises(PermissionError):
            self.save("second")
        self.sync(replace(SOURCE, raw_text="필수 설문 분석", deadline=datetime.now(timezone.utc)-timedelta(seconds=1)))
        self.assertEqual(self.watch.pending(), 0)
        self.assertEqual(self.watch.catalog("first", "A"), [])
        self.assertEqual(test_db.count("greenhouse_alerts"), 0)
