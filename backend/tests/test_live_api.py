"""실제 API 연결 검증. 외부 모델 응답과 GitHub 네트워크만 대체한다."""
import os
import threading
import unittest
from importlib.util import find_spec
from unittest.mock import patch

if any(find_spec("backend.app.services." + name) is None for name in ("sessions", "works", "postings")):
    raise unittest.SkipTest("통합 테스트에는 #54, #56, #58이 필요합니다.")

from fastapi.testclient import TestClient

from backend.app import db
from backend.app.agents.fit_search import Quote, Support
from backend.app.agents.posting_extract import _Extraction
from backend.app.agents.strategy import _Draft
from backend.app.api import COOKIE
from backend.app.api.live import create_live_app
from backend.app.services.works import Works
from backend.tests import test_db
from backend.tests.test_github import commit
from backend.tests.test_works import ME, REPO, github
from contracts import Decision, Evidence, EvidenceKind, RequirementMatch, hash_evidence

LIST = "/api/users/guest/postings"
JOB = LIST + "/survey"
CONVERSATION = "/api/conversations/guest/survey"
BODY = {"expected_version": 0, "company": "가상 기업", "position": "시장 조사", "raw_text": "설문 분석"}
QUOTE = "응답 집계"


class LiveApiTest(unittest.TestCase):
    url = ""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL=self.url, COOKIE_SECURE="0"))
        model = self.enterContext(patch("backend.app.agents.posting_extract.default_llm"))
        self.extract = model.return_value.with_structured_output.return_value.invoke
        self.extract.return_value = _Extraction(requirements=[
            {"requirement_id": "survey", "text": BODY["raw_text"], "level": "required"}])
        self.app = create_live_app()
        self.client = self.enterContext(TestClient(self.app))
        self.client.post("/api/session")
        self.sid = self.client.cookies[COOKIE]

    def test_roadmap_session_and_generation(self):
        path = "/api/me/roadmap"
        other = TestClient(self.app)
        self.assertEqual(other.get(path).status_code, 401)
        other.post("/api/session")
        self.client.put(JOB, json=BODY)
        [topic] = self.client.get(path).json()["topics"]
        target = path + "/" + topic["id"]
        with patch("backend.app.agents.roadmap.generate", return_value={"project": "설문 실습"}) as model:
            self.assertEqual(other.get(path).json()["topics"], [])
            self.assertEqual(other.post(target).status_code, 409)
            self.assertEqual(self.client.post(target).json()["kind"], "agent")
            model.assert_called_once()
        self.client.put(JOB, json=BODY | {"expected_version": 1, "raw_text": "설문 분석 경험"})
        self.assertEqual(self.client.post(target).status_code, 409)

    def test_roadmap_one_plan_at_a_time(self):
        path = "/api/me/roadmap"
        other = TestClient(self.app)
        other.post("/api/session")
        for client in (self.client, other):
            client.put(JOB, json=BODY)
        target, others = (path + "/" + c.get(path).json()["topics"][0]["id"] for c in (self.client, other))
        entered, release, first = threading.Event(), threading.Event(), {}

        def slow(topic):
            entered.set()
            release.wait(5)
            return {"project": "설문 실습"}

        with patch("backend.app.agents.roadmap.generate", side_effect=slow) as model:
            worker = threading.Thread(target=lambda: first.update(r=self.client.post(target)))
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                second = TestClient(self.app)
                second.cookies.set(COOKIE, self.sid)
                self.assertEqual(second.post(target).status_code, 429)
                self.assertEqual(model.call_count, 1)
                release.set()
                self.assertEqual(other.post(others).status_code, 200)  # 다른 세션은 막지 않는다
            finally:
                release.set()
                worker.join(5)
            self.assertEqual(first["r"].status_code, 200)
            self.assertEqual(self.client.post(target).status_code, 200)  # 끝나면 다시 만들 수 있다
        with patch("backend.app.agents.roadmap.plan", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.client.post(target)
        self.assertEqual(self.client.post(path + "/none").status_code, 409)  # 오류 뒤에도 잠기지 않는다

    def test_input_and_session_scope(self):
        other = TestClient(self.app)
        self.assertEqual(other.put(JOB, json=BODY).status_code, 401)
        for extra in ({"session_id": "other"}, {"posting_version": 99}, {"raw_text": "  "},
                      {"deadline": "2026-12-16T00:00:00"}):
            self.assertEqual(self.client.put(JOB, json=BODY | extra).status_code, 422)
        self.extract.assert_not_called()
        self.assertEqual(self.client.put(JOB, json=BODY).json()["decision"], "HOLD")
        self.assertIsNone(self.client.put(JOB, json=BODY).json())
        correction = BODY | {"raw_text": "설문 분석 경험"}
        self.assertEqual(self.client.put(JOB, json=correction).status_code, 409)
        self.extract.assert_called_once()
        self.assertEqual(self.client.put(JOB, json=correction | {"expected_version": 1}).status_code, 200)
        self.assertEqual(self.client.get(LIST).json()[0]["version"], 2)
        other.post("/api/session")
        self.assertEqual(other.get(LIST).json(), [])
        self.assertEqual(other.get(CONVERSATION).status_code, 404)
        self.assertEqual(self.client.delete("/api/session").status_code, 204)
        self.assertEqual(self.client.get(LIST).status_code, 401)
        with self.assertRaises(db.SessionGone):
            self.app.state.reassess(self.sid, "guest", None, None)

    def test_failures_yield_to_new_jobs_and_stop_automatic_retry(self):
        for i in range(5):
            self.client.put(JOB + str(i), json=BODY)
        check = self.app.state.document_check
        check.store.save(self.sid, "신입", None)
        with patch("backend.app.agents.qualifications.extract", side_effect=ValueError) as model:
            for _ in range(8):
                check.refresh(self.sid, limit=3, automatic=True)
            self.assertEqual(model.call_count, 15)
            self.assertTrue(all(row["paused"] for row in check.read(self.sid)))
            self.assertEqual(len(check.store.get(self.sid).reports), 5)
        with patch("backend.app.agents.qualifications.extract", return_value=[]) as model:
            check.refresh(self.sid, limit=3)
            self.assertEqual(model.call_count, 3)

    def test_manual_retry_resumes_after_limit(self):
        for i in range(4):
            self.client.put(JOB + str(i), json=BODY)
        self.app.state.document_check.store.save(self.sid, "신입", None)
        with patch("backend.app.agents.qualifications.extract", return_value=[]) as model:
            for expected in (3, 4):
                rows = self.client.post("/api/me/resume/checks").json()
                self.assertEqual(sum(r["assessment"] is not None for r in rows), expected)
                self.assertEqual(model.call_count, expected)

    def test_failed_check_can_retry_and_does_not_duplicate_during_refresh(self):
        client = self.client
        client.put(JOB, json=BODY)
        path = "/api/me/resume"
        with patch("backend.app.agents.qualifications.extract", side_effect=ValueError("private")):
            client.put(path, json={"body": "신입", "previous": None})
        self.assertIsNone(client.get(path + "/checks").json()[0]["assessment"])

        def overlap(*args):
            self.app.state.document_check.refresh(self.sid)
            return []

        with patch("backend.app.agents.qualifications.extract", side_effect=overlap) as model:
            result = client.post(path + "/checks").json()
            self.assertEqual(result[0]["assessment"]["gate"], "check")
            self.assertEqual(model.call_count, 1)

    def test_document_changes_recheck_without_mutating_original_decision(self):
        from backend.app.agents.qualifications import Claim

        client = self.client
        client.put(JOB, json=BODY)
        path = "/api/me/resume"
        data = {"body": "신입", "previous": None}
        with patch("backend.app.agents.qualifications.extract", return_value=[]) as model:
            rev = client.put(path, json=data).json()["revision"]
            first = client.get(path + "/checks").json()[0]
            self.assertEqual(first["assessment"]["gate"], "check")
            client.put(path, json=data | {"previous": rev})
            client.post(path + "/checks")
            self.assertEqual(model.call_count, 1)
            model.return_value = [Claim(requirement_id="survey", kind="skill", source="portfolio",
                                        quote="설문 분석을 담당했습니다", extent="full")]
            client.post("/api/users/guest/works/portfolio", json={"title": "자료", "text": "설문 분석을 담당했습니다"})
            report = client.get(path + "/checks").json()[0]
            self.assertEqual(report["assessment"]["gate"], "met")
            self.assertEqual(report["previous"]["gate"], "check")
            self.assertEqual(report["assessment"]["findings"][0]["source"], "portfolio")
            self.assertEqual(model.call_count, 2)
            self.assertEqual(client.get(CONVERSATION).json()["response"]["decision"], "HOLD")
            model.return_value = []
            second = client.put(path, json={"body": "이력 수정", "previous": rev}).json()
            self.assertEqual(client.get(path + "/checks").json()[0]["assessment"]["gate"], "check")
            self.assertEqual(model.call_count, 3)
            client.delete(path, params={"previous": second["revision"]})
            self.assertEqual(client.get(path + "/checks").json(), [])

    def test_new_work_and_new_posting_recheck_saved_resume(self):
        client = self.client
        path = "/api/me/resume"
        client.put(JOB, json=BODY)
        commit_evidence = Evidence(evidence_id="c1", version="a" * 40, kind=EvidenceKind.COMMIT, author_id="me",
                                   title="설문 분석", excerpt="응답 집계", location="survey.py")
        with patch("backend.app.agents.qualifications.extract", return_value=[]) as model, \
                patch("backend.app.graph.reassessment.find_support", return_value=[]):
            client.put(path, json={"body": "신입", "previous": None})
            self.assertEqual(model.call_count, 1)
            # 작업물이 늘어 재평가가 끝나면 서류 비교도 다시 돈다(비교 대기 중으로 남지 않는다)
            self.app.state.profiles.add_evidence(self.sid, "guest", [commit_evidence], ["me"])
            client.post("/api/users/guest/works/reassess")
            self.assertIsNotNone(client.get(path + "/checks").json()[0]["assessment"])
            self.assertEqual(model.call_count, 1)
            # 이력서를 저장한 뒤 새 공고를 넣어도 바로 비교한다
            client.put(LIST + "/second", json=BODY | {"position": "데이터 분석"})
            reports = {r["posting_id"]: r for r in client.get(path + "/checks").json()}
            self.assertIsNotNone(reports["second"]["assessment"])
            self.assertEqual(model.call_count, 2)

    def test_check_dropped_for_new_evidence_can_run_again_at_once(self):
        client = self.client
        path = "/api/me/resume"
        client.put(JOB, json=BODY)
        with patch("backend.app.agents.qualifications.extract", side_effect=ValueError("private")):
            client.put(path, json={"body": "신입", "previous": None})

        def evidence_arrives(*args):
            self.app.state.profiles.add_evidence(self.sid, "guest", [Evidence(
                evidence_id="c1", version="a" * 40, kind=EvidenceKind.COMMIT, author_id="me", title="t",
                excerpt="x", location="f.py")], ["me"])
            return []

        with patch("backend.app.agents.qualifications.extract", side_effect=evidence_arrives):
            self.app.state.document_check.refresh(self.sid)
        self.assertNotIn("pending", self.app.state.document_check.store.get(self.sid).reports["survey"])
        # 낡은 결과를 버린 뒤 2분을 기다리지 않고 바로 다시 비교할 수 있다
        with patch("backend.app.agents.qualifications.extract", return_value=[]) as model:
            result = client.post(path + "/checks").json()
            self.assertEqual(model.call_count, 1)
            self.assertIsNotNone(result[0]["assessment"])

    def test_work_to_pack_and_approval(self):
        self._work_to_pack()

    def test_long_portfolio_to_pack_and_approval(self):
        sentence = "고객 설문 분석을 맡았습니다."
        tail = "\n- " + sentence + " 이후 행사 배너도 만들었습니다."
        text = "가" * (30000 - len(tail)) + tail
        document = Evidence(evidence_id="portfolio", version="v1", kind=EvidenceKind.PORTFOLIO,
                            author_id="self", title="제출용", excerpt=text, location="붙여넣기")
        self.assertEqual(hash_evidence([document]), hash_evidence([]))
        self.app.state.profiles.add_evidence(self.sid, "guest", [document], ["self"])
        self._work_to_pack(sentence)

    def _work_to_pack(self, before=""):
        self.assertEqual(self.client.put(JOB, json=BODY).json()["decision"], "HOLD")
        source = commit("a", QUOTE, account=ME)
        works = Works(self.app.state.profiles, github([source]))
        author = works.preview(REPO).authors[0].author_id
        added = works.add_github(self.sid, "guest", REPO, [author])
        ids = added.evidence_ids
        support = Support(RequirementMatch(requirement_id="survey", status="partial", evidence_ids=ids),
                          [Quote(ids[0], QUOTE)])
        with patch("backend.app.graph.reassessment.find_support", return_value=[support]), \
                patch("backend.app.agents.strategy.default_llm") as model:
            invoke = model.return_value.with_structured_output.return_value.invoke
            invoke.return_value = _Draft(
                after="응답 집계를 맡았습니다.", sentence_evidence_ids=ids,
                questions=[{"text": text, "evidence_ids": ids} for text in ("집계 기준은?", "도구는?", "검증 방법은?")])
            result = self.app.state.reassess(self.sid, "guest", works, added)
            self.assertEqual(result["survey"].decision, Decision.ACTION)
            [topic] = self.client.get("/api/me/roadmap").json()["topics"]
            self.assertEqual(topic["sources"][0]["status"], "partial")
            invoke.assert_called_once()
            prompt = invoke.call_args.args[0][1][1]
            self.assertIn(f"<before>\n{before}\n</before>", prompt)
            self.assertNotIn("가" * 100, prompt)
            self.assertNotIn("행사 배너", prompt)
            self.assertEqual(self.app.state.reassess(self.sid, "guest", works, added), {})
        conversation = self.client.get(CONVERSATION).json()
        self.assertEqual(conversation["pack"]["sentence"]["before"], before)
        self.assertNotIn("portfolio", conversation["pack"]["sentence"]["evidence_ids"])
        self.assertEqual(len(conversation["pack"]["questions"]), 3)
        approval = conversation["approval"]
        request = {"approval_id": approval["approval_id"], "document_hash": approval["document_hash"], "approve": True}
        for _ in range(2):
            self.assertEqual(self.client.post(CONVERSATION + "/approval", json=request).json()["status"], "approved")
        sent = self.client.get("/api/outbox")
        self.assertEqual(len(sent.json()), 1)
        self.assertNotIn("session_id", sent.json()[0])
        self.assertNotIn(self.sid, sent.text)


@unittest.skipUnless(test_db.URL and test_db.LOCAL, "로컬 PostgreSQL 필요")
class PostgresLiveApiTest(LiveApiTest):
    url = test_db.URL

    @classmethod
    def setUpClass(cls):
        test_db.setUpModule()
        cls.addClassCleanup(test_db.tearDownModule)

    def test_resume_restart_and_guest_reset(self):
        path = "/api/me/resume"
        first = self.client.put(path, json={"body": "재시작 검증", "previous": None, "file_name": "이전.pdf"}).json()
        self.client.put(path, json={"body": "재시작 검증", "previous": first["revision"], "file_name": "이력서.pdf"})
        with TestClient(create_live_app()) as second:
            second.cookies.set(COOKIE, self.sid)
            self.assertEqual(second.get(path).json(),
                             {"body": "재시작 검증", "revision": first["revision"], "file_name": "이력서.pdf"})
            self.assertEqual(second.delete("/api/session").status_code, 204)
            self.assertEqual(test_db.count("saved_resumes", "session_id=%s", (self.sid,)), 0)

    def test_new_server_recovers_posting(self):
        self.client.put(JOB, json=BODY)
        with TestClient(create_live_app()) as second:
            second.cookies.set(COOKIE, self.sid)
            self.assertEqual(second.get(LIST).json()[0]["raw_text"], BODY["raw_text"])
            self.assertEqual(second.get(CONVERSATION).json()["response"]["decision"], "HOLD")
