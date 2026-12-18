"""공고 저장과 작업물 전달. #56의 Works.event만 테스트 대역으로 바꾼다."""
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from backend.app import db
from backend.app.agents.base import AgentFailure
from backend.app.agents.experience import experience_agent
from backend.app.agents.fake import FAKE_AGENTS
from backend.app.agents.posting_extract import ExtractionError
from backend.app.graph.orchestrator import Orchestrator, memory_checkpointer
from backend.app.graph.reassessment import reassessment_agent
from backend.app.services.outbox import MemoryOutbox, PostgresOutbox
from backend.app.services.postings import ExtractionMemo, SavedPostings
from backend.app.services.profiles import MemoryProfiles, PostgresProfiles, Profile
from backend.tests import test_db
from contracts import (ApprovalRequest, ApprovalStatus, Decision, Event, EventType, Evidence, EvidenceKind,
                       Posting, Requirement, RequirementLevel, hash_evidence)

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)
JOB = Posting(posting_id="job", version=1, company="가상 회사", position="기획", raw_text="설문 분석",
              requirements=[Requirement(requirement_id="survey", text="설문 분석", level=RequirementLevel.REQUIRED)])


class SavedTest(unittest.TestCase):
    locks = None

    def setUp(self):
        self.saver = memory_checkpointer()
        self.profiles, self.outbox = MemoryProfiles(), MemoryOutbox()
        self.start()

    def start(self):
        self.sessions = SimpleNamespace(valid=lambda sid: True, lock=threading.RLock())
        self.agents = replace(FAKE_AGENTS, experience=experience_agent(self.profiles),
                              fit=reassessment_agent(self.profiles, {"survey": ["응답 집계"]}))
        self.service = SavedPostings(self.agents, self.profiles, self.outbox, self.saver,
                                     self.sessions, locks=self.locks, now=lambda: NOW)
        self.app = Orchestrator(self.agents, self.outbox, self.saver, lambda: NOW)

    def add(self, key, text):
        item = Evidence(evidence_id=key, version="1", kind=EvidenceKind.COMMIT, author_id="me",
                        title=key, excerpt=text, location="survey.py:1")
        ids = self.profiles.add_evidence("s", "A", [item])
        return SimpleNamespace(evidence_ids=ids, evidence_hash=hash_evidence(self.profiles.get("s", "A").evidence))

    @staticmethod
    def event(session_id, user_id, posting_id, version, added):
        return Event(event_id=f"work-{version}-{added.evidence_hash}", type=EventType.EVIDENCE_ADDED,
                     session_id=session_id, user_id=user_id, posting_id=posting_id, posting_version=version,
                     evidence_ids=added.evidence_ids, evidence_hash=added.evidence_hash, received_at=NOW)

    def test_hold_survives_unrelated_work_and_uses_latest_version(self):
        self.profiles.put("s", "A", Profile(confirmed_author_ids=["me"]))
        self.assertEqual(self.service.receive("s", "A", JOB).decision, Decision.HOLD)
        latest = JOB.model_copy(update={"version": 2, "raw_text": "설문 분석 및 보고"})
        self.assertEqual(self.service.receive("s", "A", latest).decision, Decision.SILENT)
        self.assertIsNone(self.service.receive("s", "A", JOB))
        self.assertIsNone(self.service.receive("s", "A", latest))
        with self.assertRaises(ValueError):
            self.service.receive("s", "A", latest.model_copy(update={"raw_text": "충돌"}))
        self.assertEqual(self.service.list("s", "A"), [latest])
        other = self.add("memo", "회의 기록")
        self.assertEqual(self.service.reassess("s", "A", self, other)["job"].decision, Decision.SILENT)
        self.assertEqual(self.service.reassess("s", "A", self, other), {})
        added = self.add("personal", "응답 집계")
        result = self.service.reassess("s", "A", self, added)
        self.assertEqual(result["job"].decision, Decision.ACTION)
        self.assertEqual(self.app.state("s", "A", "job")["pack"].posting_version, 2)
        self.assertEqual(self.service.reassess("s", "A", self, self.add("personal", "응답 집계")), {})
        self.assertEqual(self.service.reassess("s", "A", self, self.add("another", "응답 집계")), {})

    def test_changed_requirements_invalidate_old_approval(self):
        self.profiles.put("s", "A", Profile(confirmed_author_ids=["me"]))
        self.add("personal", "응답 집계")
        self.service.receive("s", "A", JOB)
        before = self.app.state("s", "A", "job")["approval"]
        requirement = Requirement(requirement_id="new", text="인터뷰", level=RequirementLevel.REQUIRED)
        changed = JOB.model_copy(update={"version": 2, "raw_text": "인터뷰", "requirements": [requirement]})
        self.assertEqual(self.service.receive("s", "A", changed).decision, Decision.HOLD)
        request = ApprovalRequest(approval_id=before.approval_id, document_hash=before.document_hash, approve=True)
        self.assertEqual(self.app.answer("s", "A", "job", request).status, ApprovalStatus.INVALIDATED)
        self.assertEqual(self.outbox.list("s"), [])

    def test_scope_and_deadlines(self):
        self.service.receive("s", "A", JOB)
        self.service.receive("s", "A", JOB.model_copy(update={"posting_id": "second"}))
        self.service.receive("s", "A", JOB.model_copy(update={"posting_id": "closed", "deadline": NOW}))
        self.service.receive("s2", "A", JOB.model_copy(update={"posting_id": "private"}))
        self.service.receive("s", 'A%_"', JOB.model_copy(update={"posting_id": "other"}))
        self.assertEqual([p.posting_id for p in self.service.list("s", 'A%_"')], ["other"])
        self.assertEqual(self.service.list("s", "A%"), [])
        result = self.service.reassess("s", "A", self, self.add("work", "메모"))
        self.assertEqual(set(result), {"job", "second"})
        self.sessions.valid = lambda sid: False
        with self.assertRaises(PermissionError):
            self.service.receive("s", "A", JOB)

    @patch("backend.app.services.postings.extract_requirements", return_value=JOB.requirements)
    def test_pasted_text_checks_version_before_extraction(self, extract):
        def submit(text, version):
            return self.service.receive_text("s", "A", posting_id="job", company=JOB.company,
                                             position=JOB.position, raw_text=text, deadline=None,
                                             expected_version=version)

        self.assertEqual(submit(JOB.raw_text, 0).decision, Decision.HOLD)
        self.assertIsNone(submit(JOB.raw_text, 0))
        with self.assertRaises(ValueError):
            submit("과거 화면에서 정정", 0)
        extract.assert_called_once()
        submit("설문 분석 보완", 1)
        extract.assert_called_with("설문 분석 보완", JOB.requirements, None)
        extract.side_effect = ExtractionError("추출 실패")
        self.assertEqual(submit("실패한 정정", 2).decision, Decision.HOLD)
        [latest] = self.service.list("s", "A")
        self.assertEqual((latest.version, latest.raw_text), (2, "설문 분석 보완"))

    @patch("backend.app.services.postings.extract_requirements", return_value=JOB.requirements)
    def test_resend_after_later_failure_reuses_extraction(self, extract):
        """추출 뒤 단계가 실패해 되돌린 공고를 같은 원문으로 다시 보내면 추출을 다시 하지 않는다(#106)."""
        failing = {"on": True}

        def fit(state):
            if failing["on"]:
                raise AgentFailure("일시 실패")
            return self.agents.fit(state)

        self.service = SavedPostings(replace(self.agents, fit=fit), self.profiles, self.outbox, self.saver,
                                     self.sessions, locks=self.locks, now=lambda: NOW)

        def submit(text, user="A"):
            return self.service.receive_text("s", user, posting_id="job", company=JOB.company, position=JOB.position,
                                             raw_text=text, deadline=None, expected_version=0)

        self.assertEqual(submit(JOB.raw_text).decision, Decision.HOLD)  # fit 실패 → HOLD, 상태 되돌림
        self.assertEqual(self.service.list("s", "A"), [])
        failing["on"] = False
        submit(JOB.raw_text)
        extract.assert_called_once()
        [saved] = self.service.list("s", "A")
        self.assertEqual(saved.requirements, JOB.requirements)
        submit(JOB.raw_text, user="B")  # 다른 사용자는 같은 원문이어도 따로 추출한다
        self.assertEqual(extract.call_count, 2)

    @patch.dict("os.environ", {"PROOFIT_REUSE_EXTRACTION": "0"})
    @patch("backend.app.services.postings.extract_requirements", return_value=JOB.requirements)
    def test_reuse_can_be_turned_off(self, extract):
        def fit(state):
            raise AgentFailure("일시 실패")

        self.service = SavedPostings(replace(self.agents, fit=fit), self.profiles, self.outbox, self.saver,
                                     self.sessions, locks=self.locks, now=lambda: NOW)
        for _ in range(2):
            self.service.receive_text("s", "A", posting_id="job", company=JOB.company, position=JOB.position,
                                      raw_text=JOB.raw_text, deadline=None, expected_version=0)
        self.assertEqual(extract.call_count, 2)

    def test_memo_forgets_changed_input(self):
        memo, calls = ExtractionMemo(maxsize=1), []

        def run(key, text):
            return memo.run(key, ExtractionMemo.fingerprint(text, None, None), lambda: calls.append(text) or [text])

        run(("s", "A", "job"), "v1")
        run(("s", "A", "job"), "v1")
        run(("s", "A", "job"), "v2")  # 원문이 바뀌면 다시 추출
        run(("s", "A", "other"), "v1")  # 크기 1을 넘어 job은 잊는다
        run(("s", "A", "job"), "v2")
        self.assertEqual(calls, ["v1", "v2", "v1", "v2"])

    @patch("backend.app.services.postings.extract_requirements", side_effect=ExtractionError("추출 실패"))
    def test_unread_correction_blocks_approval(self, extract):
        self.profiles.put("s", "A", Profile(confirmed_author_ids=["me"]))
        self.add("personal", "응답 집계")
        self.service.receive("s", "A", JOB)
        before = self.app.state("s", "A", "job")["approval"]
        result = self.service.receive_text("s", "A", posting_id="job", company=JOB.company,
                                           position=JOB.position, raw_text="정정", deadline=None, expected_version=1)
        self.assertEqual(result.decision, Decision.HOLD)
        request = ApprovalRequest(approval_id=before.approval_id, document_hash=before.document_hash, approve=True)
        self.assertEqual(self.app.answer("s", "A", "job", request).status, ApprovalStatus.INVALIDATED)
        self.assertEqual(self.outbox.list("s"), [])

    def test_concurrent_duplicate(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: self.service.receive("s", "A", JOB), range(2)))
        self.assertEqual(sum(reply is not None for reply in replies), 1)


@unittest.skipUnless(test_db.URL and test_db.LOCAL, "로컬 PostgreSQL 필요")
class PostgresSavedTest(SavedTest):
    @classmethod
    def setUpClass(cls):
        test_db.setUpModule()
        cls.addClassCleanup(test_db.tearDownModule)

    def setUp(self):
        test_db.clear()
        self.locks = test_db.LOCKS
        self.saver = db.checkpointer(test_db.POOL)
        self.profiles, self.outbox = PostgresProfiles(test_db.POOL), PostgresOutbox(test_db.POOL)
        self.start()

    def test_restart_and_reset(self):
        self.service.receive("s", "A", JOB)
        self.saver = db.checkpointer(test_db.POOL)
        self.start()
        self.assertEqual(self.service.list("s", "A"), [JOB])
        db.delete_session(test_db.POOL, self.locks, "s")
        self.assertEqual(self.service.list("s", "A"), [])
