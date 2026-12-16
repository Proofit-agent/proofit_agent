"""작업물 추가 경로(#63). 외부 모델 응답과 GitHub 네트워크만 대체한다. S08, S09."""
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import db
from backend.app.agents.fit_search import Quote, Support
from backend.app.agents.posting_extract import _Extraction
from backend.app.agents.strategy import _Draft
from backend.app.api.live import create_live_app
from backend.tests import test_db
from backend.tests.test_github import commit
from backend.tests.test_works import MATE, ME, REPO, github
from contracts import RequirementMatch

USER = "/api/users/guest"
WORKS = USER + "/works"
JOB = USER + "/postings/survey"
POSTING = {"expected_version": 0, "company": "가상 기업", "position": "시장 조사", "raw_text": "설문 분석"}
QUOTE = "feat: 응답 집계"


class WorksApiTest(unittest.TestCase):
    url = ""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL=self.url, COOKIE_SECURE="0"))
        model = self.enterContext(patch("backend.app.agents.posting_extract.default_llm"))
        model.return_value.with_structured_output.return_value.invoke.return_value = _Extraction(requirements=[
            {"requirement_id": "survey", "text": POSTING["raw_text"], "level": "required"}])
        self.mine = commit("b", QUOTE, account=ME)
        self.team = commit("a", "docs: 팀 README", account=MATE, email="mate@example.com", name="팀원")
        self.enterContext(patch("backend.app.api.live.GitHub", return_value=github([self.team, self.mine])))
        self.app = create_live_app()
        self.client = self.enterContext(TestClient(self.app))
        self.client.post("/api/session")

    def me(self):
        authors = self.client.post(WORKS + "/github/preview", json={"url": REPO}).json()["authors"]
        return next(a["author_id"] for a in authors if a["label"] == "me")

    def add_mine(self):
        return self.client.post(WORKS + "/github", json={"url": REPO, "author_ids": [self.me()]})

    def model_finds(self, quote=QUOTE):
        """적합도 모델은 넘겨받은 본인 근거에서 인용을 찾았다고 답하고, 지원 전략은 대비 팩을 쓴다."""
        found = []

        def find(requirements, evidence, llm=None, documents=()):
            ids = [e.evidence_id for e in evidence if e.excerpt.startswith(quote)]
            found[:] = ids
            match = RequirementMatch(requirement_id="survey", status="partial" if ids else "unverified", evidence_ids=ids)
            return [Support(match, [Quote(ids[0], quote)] if ids else [])]
        self.enterContext(patch("backend.app.graph.reassessment.find_support", side_effect=find))
        strategy = self.enterContext(patch("backend.app.agents.strategy.default_llm"))
        strategy.return_value.with_structured_output.return_value.invoke.side_effect = lambda *_, **__: _Draft(
            after="응답 집계를 맡았습니다.", sentence_evidence_ids=found,
            questions=[{"text": t, "evidence_ids": found} for t in ("집계 기준은?", "도구는?", "검증 방법은?")])

    def test_needs_own_session(self):
        stranger = TestClient(self.app)
        for method, path, body in (("post", WORKS + "/github/preview", {"url": REPO}),
                                   ("post", WORKS + "/github", {"url": REPO, "author_ids": ["x"]}),
                                   ("post", WORKS + "/til", {"title": "t", "text": "b"}),
                                   ("post", WORKS + "/reassess", None), ("get", WORKS, None)):
            sent = stranger.get(path) if method == "get" else stranger.post(path, json=body)
            self.assertEqual(sent.status_code, 401, path)
        self.add_mine()
        stranger.post("/api/session")
        self.assertEqual(stranger.get(WORKS).json(), [])  # 다른 세션의 근거는 보이지 않는다
        self.assertEqual(self.client.delete("/api/session").status_code, 204)
        self.assertEqual(self.client.get(WORKS).status_code, 401)

    def test_preview_has_no_email(self):
        response = self.client.post(WORKS + "/github/preview", json={"url": REPO})
        self.assertEqual(response.json()["repo"], "team/app")
        self.assertEqual(sorted(a["label"] for a in response.json()["authors"]), ["mate", "me"])
        self.assertNotIn("@", response.text)

    def test_wrong_input_is_422_with_message(self):
        response = self.client.post(WORKS + "/github/preview", json={"url": "https://example.com/x"})
        self.assertEqual(response.status_code, 422)
        self.assertIn("GitHub", response.json()["detail"])
        self.assertEqual(self.client.post(WORKS + "/github", json={"url": REPO, "author_ids": []}).status_code, 422)
        response = self.client.post(WORKS + "/github", json={"url": REPO, "author_ids": ["github:999"]})
        self.assertEqual(response.status_code, 422)  # 이 링크에 커밋이 없는 작성자
        response = self.client.post(WORKS + "/til", json={"title": "  ", "text": "본문"})
        self.assertEqual((response.status_code, response.json()["detail"]), (422, "제목과 본문을 모두 넣어 주세요."))
        self.assertEqual(self.client.post(WORKS + "/til", json={"title": "t", "text": "b", "author_id": "x"}).status_code,
                         422)
        self.assertEqual(self.client.get(WORKS).json(), [])

    def test_team_commit_is_not_added(self):
        """S09: 고른 본인 작성자의 커밋만 들어간다. 같은 링크를 다시 넣으면 새 근거가 없다."""
        response = self.add_mine().json()
        self.assertEqual((len(response["evidence_ids"]), response["left"], response["results"]), (1, 0, {}))
        listed = self.client.get(WORKS).json()
        self.assertEqual([e["excerpt"].splitlines()[0] for e in listed], [QUOTE])
        self.assertEqual(self.add_mine().json()["evidence_ids"], [])

    def test_til_is_own_record(self):
        body = {"title": "노션 작업 일지", "text": "설문 응답을 집계했다"}
        first = self.client.post(WORKS + "/til", json=body).json()
        self.assertEqual(len(first["evidence_ids"]), 1)
        self.assertEqual([e["kind"] for e in self.client.get(WORKS).json()], ["til"])
        self.assertEqual(self.client.post(WORKS + "/til", json=body).json()["evidence_ids"], [])

    def test_s08_hold_then_action_then_silent(self):
        self.assertEqual(self.client.put(JOB, json=POSTING).json()["decision"], "HOLD")
        self.model_finds()
        first = self.add_mine().json()
        self.assertEqual(first["results"]["survey"]["decision"], "ACTION")
        self.assertEqual(self.add_mine().json()["results"], {})  # 같은 작업물은 다시 보지 않는다
        self.assertEqual(self.client.post(WORKS + "/reassess").json()["results"], {})  # 이미 지금 근거로 봤다
        conversation = self.client.get("/api/conversations/guest/survey").json()
        self.assertEqual(conversation["response"]["decision"], "ACTION")
        self.assertEqual(len(conversation["pack"]["questions"]), 3)

    def test_retry_after_busy_conversation(self):
        """재평가 중 다른 요청이 대화를 쥐고 있으면 근거는 남기고 retry를 알린다. 재시도로 이어서 본다."""
        self.client.put(JOB, json=POSTING)
        self.model_finds()
        with patch.object(self.app.state, "reassess", side_effect=db.ConversationBusy("처리 중")):
            first = self.add_mine().json()
        self.assertEqual((len(first["evidence_ids"]), first["results"], first["retry"]), (1, {}, True))
        again = self.client.post(WORKS + "/reassess").json()
        self.assertEqual((again["evidence_ids"], again["results"]["survey"]["decision"], again["retry"]),
                         ([], "ACTION", False))

    def test_reset_session_gets_no_evidence(self):
        """초기화를 기다린 등록은 지운 세션에 근거를 다시 남기지 않는다."""
        sid = self.client.cookies["proofit_session"]
        self.client.delete("/api/session")
        with self.assertRaises(db.SessionGone):
            with self.app.state.session_guard(sid, "guest"):
                pass
        self.assertEqual(self.app.state.profiles.get(sid, "guest").evidence, [])


@unittest.skipUnless(test_db.URL and test_db.LOCAL, "로컬 PostgreSQL 필요")
class PostgresWorksApiTest(WorksApiTest):
    url = test_db.URL

    @classmethod
    def setUpClass(cls):
        test_db.setUpModule()
        cls.addClassCleanup(test_db.tearDownModule)

    def setUp(self):
        test_db.clear()
        super().setUp()
