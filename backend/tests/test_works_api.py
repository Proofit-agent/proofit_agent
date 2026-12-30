"""작업물 추가 경로(#63). 외부 모델 응답과 GitHub 네트워크만 대체한다. S08, S09."""
import os
import unittest
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import db
from backend.app.agents.fit_search import Quote, Support
from backend.app.agents.posting_extract import _Extraction
from backend.app.agents.strategy import _Draft
from backend.app.api.live import create_live_app
from backend.app.api.works import _Jobs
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
    serverless = False

    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL=self.url, COOKIE_SECURE="0"))
        model = self.enterContext(patch("backend.app.agents.posting_extract.default_llm"))
        model.return_value.with_structured_output.return_value.invoke.return_value = _Extraction(requirements=[
            {"requirement_id": "survey", "text": POSTING["raw_text"], "level": "required"}])
        self.mine = commit("b", QUOTE, account=ME)
        self.team = commit("a", "docs: 팀 README", account=MATE, email="mate@example.com", name="팀원")
        self.requests = []
        self.enterContext(patch("backend.app.api.live.GitHub",
                                return_value=github([self.team, self.mine], self.requests)))
        self.app = create_live_app(serverless=self.serverless)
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
            match = RequirementMatch(requirement_id="survey", status="partial" if ids else "unverified", evidence_ids=ids,
                                     note="응답 집계 커밋으로 확인" if ids else "")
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
        self.assertEqual((len(response["evidence_ids"]), response["left"], response["reassessing"]), (1, 0, True))
        listed = self.client.get(WORKS).json()
        self.assertEqual([e["excerpt"].splitlines()[0] for e in listed], [QUOTE])
        self.assertEqual(self.add_mine().json(), {"evidence_ids": [], "left": 0, "reassessing": False})

    def test_experience_cards_s09_s08(self):
        """#87: 팀원 커밋은 카드가 아니고, 같은 자료를 다시 넣어도 카드가 늘지 않는다. 판단에 쓰인 요건이 연결된다."""
        self.assertEqual(self.client.put(JOB, json=POSTING).json()["decision"], "HOLD")
        self.model_finds()
        self.add_mine()
        self.add_mine()
        self.client.post(WORKS + "/til", json={"title": "일지", "text": "메모"})
        self.client.post(WORKS + "/til", json={"title": "일지", "text": "메모"})
        cards = self.client.get(WORKS).json()
        self.assertEqual(sorted((c["kind"], c["proof"]) for c in cards), [("commit", "verified"), ("til", "stated")])
        self.assertNotIn("mate@example.com", str(cards))
        commit_card = next(c for c in cards if c["kind"] == "commit")
        self.assertEqual([(l["posting_id"], l["requirement_id"]) for l in commit_card["links"]], [("survey", "survey")])

    def test_experience_card_links_survive_unchanged_requirement_edit(self):
        """#87: 요건은 그대로 두고 기업명만 고치면 판단을 건너뛰어도 연결이 남고, 요건이 바뀌면 이전 연결이 사라진다."""
        self.client.put(JOB, json=POSTING)
        self.model_finds()
        self.add_mine()

        def links():
            return [(l["posting_id"], l["requirement_id"])
                    for c in self.client.get(WORKS).json() if c["kind"] == "commit" for l in c["links"]]
        self.assertEqual(links(), [("survey", "survey")])

        renamed = self.client.put(JOB, json={**POSTING, "expected_version": 1, "company": "다른 기업"})
        self.assertEqual((renamed.status_code, renamed.json()["decision"]), (200, "SILENT"))
        self.assertEqual(links(), [("survey", "survey")])

        model = self.enterContext(patch("backend.app.agents.posting_extract.default_llm"))
        model.return_value.with_structured_output.return_value.invoke.return_value = _Extraction(requirements=[
            {"requirement_id": "report", "text": "보고서 작성", "level": "required"}])
        changed = self.client.put(JOB, json={**POSTING, "expected_version": 2, "raw_text": "보고서 작성"})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(links(), [])

    def test_til_is_own_record(self):
        body = {"title": "노션 작업 일지", "text": "설문 응답을 집계했다"}
        first = self.client.post(WORKS + "/til", json=body).json()
        self.assertEqual(len(first["evidence_ids"]), 1)
        self.assertEqual([e["kind"] for e in self.client.get(WORKS).json()], ["til"])
        self.assertEqual(self.client.post(WORKS + "/til", json=body).json()["evidence_ids"], [])

    def test_s08_hold_then_action_then_silent(self):
        self.assertEqual(self.client.put(JOB, json=POSTING).json()["decision"], "HOLD")
        self.model_finds()
        self.assertTrue(self.add_mine().json()["reassessing"])  # 응답은 재평가를 기다리지 않는다
        status = self.client.get(WORKS + "/reassess").json()
        self.assertEqual((status["running"], status["failed"], status["results"]["survey"]["decision"]),
                         (False, False, "ACTION"))
        self.assertFalse(self.add_mine().json()["reassessing"])  # 같은 작업물은 다시 보지 않는다
        self.assertEqual(self.client.post(WORKS + "/reassess").status_code, 202)
        self.assertEqual(self.client.get(WORKS + "/reassess").json()["results"], {})  # 이미 지금 근거로 봤다
        conversation = self.client.get("/api/conversations/guest/survey").json()
        self.assertEqual(conversation["response"]["decision"], "ACTION")
        self.assertEqual(len(conversation["pack"]["questions"]), 3)

    def conversation(self):
        return self.client.get("/api/conversations/guest/survey").json()

    def disconnect(self, evidence_id):
        return self.client.post(WORKS + "/disconnect", json={"evidence_id": evidence_id})

    def approve(self, approval):
        return self.client.post("/api/conversations/guest/survey/approval", json={
            "approval_id": approval["approval_id"], "document_hash": approval["document_hash"], "approve": True})

    def acted(self):
        """본인 커밋으로 ACTION과 승인 대기를 만든다."""
        self.client.put(JOB, json=POSTING)
        self.model_finds()
        evidence_id = self.add_mine().json()["evidence_ids"][0]
        self.assertEqual(self.conversation()["approval"]["status"], "pending")
        return evidence_id, self.conversation()["approval"]

    def test_disconnect_withdraws_result_and_approval(self):
        """#148: 해제한 근거의 승인은 무효가 되고 제출은 0건이다. 저장소를 다시 넣어도 돌아오지 않는다."""
        evidence_id, approval = self.acted()
        response = self.disconnect(evidence_id)
        self.assertEqual((response.status_code, response.json()), (200, {"withdrawn": ["survey"]}))
        self.assertEqual(self.client.get(WORKS).json(), [])
        now = self.conversation()
        self.assertEqual((now["response"]["decision"], now["response"]["citations"], now["pack"], now["approval"]),
                         ("HOLD", [], None, None))
        self.assertEqual(self.approve(approval).json()["status"], "invalidated")
        self.assertEqual(self.client.get("/api/outbox").json(), [])
        self.assertEqual(self.disconnect(evidence_id).status_code, 404)
        self.assertEqual(self.add_mine().json()["evidence_ids"], [])
        self.assertEqual(self.client.get(WORKS).json(), [])

    def test_disconnected_work_does_not_reach_the_chat(self):
        """#178: 해제한 작업물로 쓴 판단 이유와 제목을 공고 대화방의 모델에 넘기지 않는다."""
        evidence_id, _ = self.acted()

        def context():
            with patch("backend.app.agents.chat.default_llm") as factory:
                invoke = factory.return_value.with_structured_output.return_value.invoke
                invoke.side_effect = RuntimeError  # 모델에 넘긴 내용만 본다
                self.client.post("/api/chat", json={"messages": [{"role": "user", "content": "내 경험은?"}],
                                                    "posting_id": "survey"})
                return invoke.call_args.args[0][0][1]

        self.assertIn("응답 집계", context())
        self.disconnect(evidence_id)
        after = context()
        self.assertIn("미확인", after)
        self.assertNotIn("응답 집계", after)

    def test_disconnect_repo_withdraws_and_can_be_connected_again(self):
        """#148: 저장소를 해제해도 승인은 무효가 되고, 같은 저장소를 다시 넣으면 처음처럼 평가한다."""
        _, approval = self.acted()
        response = self.client.post(WORKS + "/disconnect", json={"repo": "team/app"})
        self.assertEqual(response.json(), {"withdrawn": ["survey"]})
        self.assertEqual(self.approve(approval).json()["status"], "invalidated")
        self.assertEqual(self.client.get("/api/outbox").json(), [])
        self.assertEqual(len(self.add_mine().json()["evidence_ids"]), 1)
        self.assertEqual(self.conversation()["response"]["decision"], "ACTION")

    def test_coverage_drops_on_disconnect(self):
        """#148: 해제한 커밋은 요건 충족률(#119)에서도 빠진다."""
        evidence_id, _ = self.acted()
        self.assertEqual(self.conversation()["coverage"], {"required": 50})
        self.disconnect(evidence_id)
        self.assertEqual(self.conversation()["coverage"], {"required": 0})

    def test_choosing_repo_again_is_saved_without_new_commits(self):
        """#149 리뷰: 새 커밋이 없어도 저장소를 다시 고른 사실이 저장된다(DB 포함)."""
        evidence_id = self.add_mine().json()["evidence_ids"][0]
        self.client.post(WORKS + "/disconnect", json={"repo": "team/app"})
        url = REPO + "/commit/" + evidence_id.split("@")[1]
        self.client.post(WORKS + "/github", json={"url": url, "author_ids": [self.me()]})
        session = self.client.cookies["proofit_session"]
        self.assertEqual(self.app.state.profiles.get(session, "guest").removed_repos, ["team/app"])
        self.assertEqual(self.add_mine().json()["evidence_ids"], [])
        self.assertEqual(self.app.state.profiles.get(session, "guest").removed_repos, [])

    def test_commit_link_connects_again(self):
        """#148: 사용자가 커밋 링크를 직접 넣으면 다시 연결되고, 이전과 같은 근거여도 다시 평가한다."""
        evidence_id, _ = self.acted()
        self.disconnect(evidence_id)
        url = REPO + "/commit/" + evidence_id.split("@")[1]
        added = self.client.post(WORKS + "/github", json={"url": url, "author_ids": [self.me()]}).json()
        self.assertEqual(added["evidence_ids"], [evidence_id])
        self.assertEqual(self.conversation()["response"]["decision"], "ACTION")

    def test_disconnect_reviews_again_with_what_is_left(self):
        """#148: 남은 커밋이 요건을 보여주면 그 커밋만 인용한 새 문장과 새 승인을 만든다."""
        other = commit("c", QUOTE, account=ME)
        evidence_id, approval = self.acted()
        profile = self.app.state.profiles
        session = self.client.cookies["proofit_session"]
        mine = profile.get(session, "guest").evidence[0]
        left = mine.model_copy(update={"evidence_id": "team/app@" + other["sha"], "version": other["sha"]})
        profile.add_evidence(session, "guest", [left], [mine.author_id])
        self.disconnect(evidence_id)
        now = self.conversation()
        self.assertEqual(now["response"]["decision"], "ACTION")
        self.assertEqual(now["pack"]["sentence"]["evidence_ids"], [left.evidence_id])
        self.assertNotEqual(now["approval"]["approval_id"], approval["approval_id"])
        self.assertNotIn(evidence_id, str(now))
        self.assertEqual(self.approve(approval).json()["status"], "invalidated")
        self.assertEqual(self.approve(now["approval"]).json()["status"], "approved")

    def test_disconnect_unused_work_keeps_approval(self):
        """#148: 결과에 쓰지 않은 작업물을 해제하면 승인 대기가 남고 모델을 다시 부르지 않는다."""
        _, approval = self.acted()
        til = self.client.post(WORKS + "/til", json={"title": "일지", "text": "메모"}).json()["evidence_ids"][0]
        # ACTION 공고는 새 작업물로 다시 보지 않으므로 기업명 정정으로 근거 목록만 새로 읽힌다
        self.client.put(JOB, json={**POSTING, "expected_version": 1, "company": "다른 기업"})
        with patch("backend.app.graph.reassessment.find_support") as find:
            self.assertEqual(self.disconnect(til).json(), {"withdrawn": []})
            find.assert_not_called()
        self.assertEqual(self.conversation()["approval"], approval)
        self.assertEqual(self.approve(approval).json()["status"], "approved")
        self.assertEqual(len(self.client.get("/api/outbox").json()), 1)

    def test_approval_is_checked_against_current_works(self):
        """#148: 분석 중에 해제해 대화가 아직 정리되지 않았어도, 승인하면 제출하지 않고 무효로 한다."""
        evidence_id, approval = self.acted()
        self.assertTrue(self.app.state.profiles.remove_evidence(self.client.cookies["proofit_session"], "guest", evidence_id))
        self.assertEqual(self.conversation()["approval"]["status"], "pending")
        self.assertEqual(self.approve(approval).json()["status"], "invalidated")
        self.assertEqual(self.client.get("/api/outbox").json(), [])

    def test_disconnect_after_approval_keeps_the_record(self):
        evidence_id, approval = self.acted()
        self.approve(approval)
        self.disconnect(evidence_id)
        self.assertEqual(self.approve(approval).json()["status"], "approved")
        self.assertEqual(len(self.client.get("/api/outbox").json()), 1)

    def test_disconnect_only_own_session(self):
        evidence_id = self.add_mine().json()["evidence_ids"][0]
        stranger = TestClient(self.app)
        self.assertEqual(stranger.post(WORKS + "/disconnect", json={"evidence_id": evidence_id}).status_code, 401)
        stranger.post("/api/session")
        self.assertEqual(stranger.post(WORKS + "/disconnect", json={"evidence_id": evidence_id}).status_code, 404)
        self.assertEqual(len(self.client.get(WORKS).json()), 1)

    def test_retry_after_failed_reassess(self):
        """재평가가 실패해도 근거는 남고 상태에 failed가 남는다. 재시도로 이어서 본다."""
        self.client.put(JOB, json=POSTING)
        self.model_finds()
        with patch.object(self.app.state, "reassess", side_effect=db.ConversationBusy("처리 중")):
            first = self.add_mine()
        self.assertEqual((first.status_code, len(first.json()["evidence_ids"])), (200, 1))
        self.assertEqual(self.client.get(WORKS + "/reassess").json(), {"running": False, "failed": True, "results": {}})
        self.client.post(WORKS + "/reassess")
        status = self.client.get(WORKS + "/reassess").json()
        self.assertEqual((status["failed"], status["results"]["survey"]["decision"]), (False, "ACTION"))

    def test_github_requests_are_outside_the_session_lock(self):
        """GitHub를 기다리는 동안 세션 잠금을 쥐지 않는다. 잠금 안에서는 저장만 한다."""
        me = self.me()
        guard, seen = self.app.state.session_guard, []

        @contextmanager
        def watched(session_id, user_id):
            with guard(session_id, user_id):
                seen.append(len(self.requests))
                yield
                seen.append(len(self.requests))

        with patch.object(self.app.state, "session_guard", watched):
            self.client.post(WORKS + "/github", json={"url": REPO, "author_ids": [me]})
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])  # 잠금을 쥔 동안 GitHub 요청이 없다

    def test_jobs_run_again_when_asked_while_running(self):
        """도는 중에 근거가 더 들어오면 끝난 뒤 한 번 더 돈다. 동시에 두 개를 돌리지 않는다."""
        jobs, key, runs = _Jobs(), ("s", "u"), []

        def once():
            runs.append(1)
            if len(runs) == 1:
                self.assertFalse(jobs.start(key))  # 도는 중에 들어온 요청
            return {}

        self.assertTrue(jobs.start(key))
        jobs.run(key, once)
        self.assertEqual((len(runs), jobs.status(key).running), (2, False))

    def test_portfolio_is_registered_without_reassess(self):
        """#67: 제출용 포트폴리오는 한 편만 남고, 근거 목록과 재평가에 들어가지 않는다."""
        self.assertIsNone(self.client.get(WORKS + "/portfolio").json())
        self.client.put(JOB, json=POSTING)
        body = {"title": "제출용 포트폴리오", "text": "## 프로젝트\n설문 응답 집계를 맡았다"}
        with patch.object(self.app.state, "reassess") as reassess:
            first = self.client.post(WORKS + "/portfolio", json=body).json()
            again = self.client.post(WORKS + "/portfolio", json=body).json()
            changed = self.client.post(WORKS + "/portfolio", json=body | {"text": "## 프로젝트\n설문 집계"}).json()
        reassess.assert_not_called()
        self.assertEqual((first["changed"], again["changed"], changed["changed"]), (True, False, True))
        saved = self.client.get(WORKS + "/portfolio").json()
        self.assertEqual((saved["kind"], saved["excerpt"]), ("portfolio", "## 프로젝트\n설문 집계"))
        self.assertEqual(self.client.get(WORKS).json(), [])  # 본인 근거 목록에는 나오지 않는다
        self.assertEqual(self.client.get(WORKS + "/reassess").json()["running"], False)

    def test_portfolio_input_is_checked(self):
        self.assertEqual(self.client.post(WORKS + "/portfolio", json={"title": " ", "text": "본문"}).status_code, 422)
        too_long = {"title": "t", "text": "가" * 31_000}
        response = self.client.post(WORKS + "/portfolio", json=too_long)
        self.assertEqual((response.status_code, response.json()["detail"]), (422, "포트폴리오는 30,000자까지 넣을 수 있어요."))
        stranger = TestClient(self.app)
        self.assertEqual(stranger.get(WORKS + "/portfolio").status_code, 401)
        self.assertEqual(stranger.post(WORKS + "/portfolio", json={"title": "t", "text": "b"}).status_code, 401)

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

    def test_disconnect_does_not_wait_for_a_running_review(self):
        """#148: 다른 요청이 대화를 쥐고 있으면 기다리지 않고 해제만 끝낸다. 정리되기 전에 승인해도 제출하지 않는다."""
        import psycopg

        evidence_id, approval = self.acted()
        session = self.client.cookies["proofit_session"]
        with psycopg.connect(self.url) as conn, conn.transaction(), \
                patch("backend.app.services.postings.WITHDRAW_WAIT", timedelta(milliseconds=200)), \
                patch("backend.app.db.LOCK_WAIT", timedelta(milliseconds=200)):
            conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                         (db.thread_id(session, "guest", "survey"),))
            self.assertEqual(self.disconnect(evidence_id).json(), {"withdrawn": []})
        self.assertEqual(self.client.get(WORKS).json(), [])
        self.assertEqual(self.approve(approval).json()["status"], "invalidated")
        self.assertEqual(self.client.get("/api/outbox").json(), [])


@unittest.skipUnless(test_db.URL and test_db.LOCAL, "로컬 PostgreSQL 필요")
class ServerlessWorksApiTest(PostgresWorksApiTest):
    """Vercel(#80). 위 시험 전부를 재평가 상태를 DB에 두는 PostgresJobs로 다시 돌린다."""

    serverless = True

    def test_enqueue_failure_rolls_back_evidence(self):
        """예약이 실패하면 근거만 남아 같은 작업물을 다시 넣지 못하는 일이 없어야 한다."""
        jobs = self.app.state.work_jobs
        with patch.object(jobs, "start", side_effect=RuntimeError("예약 중단")):
            with self.assertRaisesRegex(RuntimeError, "예약 중단"):
                self.add_mine()
            with self.assertRaisesRegex(RuntimeError, "예약 중단"):
                self.client.post(WORKS + "/til", json={"title": "t", "text": "b"})
        self.assertEqual(self.client.get(WORKS).json(), [])
        self.assertEqual(jobs.pending(), [])
        self.assertTrue(self.add_mine().json()["reassessing"])

    def test_retry_after_commit_before_background_task(self):
        """등록 응답 전 서버가 중단돼도 같은 TIL을 다시 넣으면 기존 예약을 이어받는다."""
        from backend.app.services.works import Works

        body = {"title": "t", "text": "b"}
        original = Works.add_til

        def interrupted(*args):
            original(*args)
            raise RuntimeError("응답 중단")

        with patch.object(Works, "add_til", interrupted), self.assertRaisesRegex(RuntimeError, "응답 중단"):
            self.client.post(WORKS + "/til", json=body)
        jobs = self.app.state.work_jobs
        self.assertEqual(jobs.pending(), [(self.client.cookies["proofit_session"], "guest")])
        retry = self.client.post(WORKS + "/til", json=body).json()
        self.assertEqual(retry, {"evidence_ids": [], "left": 0, "reassessing": True})
        self.assertEqual(jobs.pending(), [])
        self.assertFalse(self.client.post(WORKS + "/til", json=body).json()["reassessing"])

    def test_crash_after_action_recovers_only_this_job(self):
        """S08·S10: 대화만 커밋된 순간 중단되면 승인 요청을 다시 만들지 않고 복원한다."""
        self.client.put(JOB, json=POSTING)
        self.model_finds()
        jobs = self.app.state.work_jobs
        key = (self.client.cookies["proofit_session"], "guest")
        with patch.object(jobs, "run"):
            self.add_mine()
        real = self.app.state.reassess

        def stop_after_checkpoint(*args):
            self.assertEqual(real(*args)["survey"].decision, "ACTION")
            raise SystemExit

        with patch.object(self.app.state, "reassess", side_effect=stop_after_checkpoint), self.assertRaises(SystemExit):
            self.app.state.run_work_job(key)
        path = "/api/conversations/guest/survey"
        saved = self.client.get(path).json()
        with TestClient(create_live_app(serverless=True)) as other:
            other.cookies.update(self.client.cookies)
            status = other.get(WORKS + "/reassess").json()
            self.assertEqual(status, {"running": False, "failed": False, "results": {"survey": saved["response"]}})
            current = other.get(path).json()
            self.assertEqual(current["approval"], saved["approval"])
            self.assertEqual(current["pack"], saved["pack"])
            other.post(WORKS + "/reassess")
            self.assertEqual(other.get(WORKS + "/reassess").json()["results"], {})

    def test_status_request_finishes_a_lost_background_job(self):
        """응답 뒤 인스턴스가 멈춰 BackgroundTasks가 돌지 못해도, 화면이 상태를 물을 때 이어서 끝낸다."""
        self.client.put(JOB, json=POSTING)
        self.model_finds()
        with patch.object(self.app.state.work_jobs, "run"):  # 응답 뒤 작업이 사라진 경우
            self.assertTrue(self.add_mine().json()["reassessing"])
        status = self.client.get(WORKS + "/reassess").json()
        self.assertEqual((status["running"], status["results"]["survey"]["decision"]), (False, "ACTION"))

    def test_status_waits_when_the_database_has_no_free_connection(self):
        """#192: 재평가용 DB 연결을 얻지 못하면 500이 아니라 검토 중이다. 횟수를 세지 않고, 연결이 나면 끝낸다."""
        import psycopg

        from backend.app.api import work_jobs

        self.client.put(JOB, json=POSTING)
        self.model_finds()
        full = patch.object(work_jobs.psycopg, "connect", side_effect=psycopg.OperationalError("max clients reached"))
        with full:
            self.assertTrue(self.add_mine().json()["reassessing"])
            for _ in range(work_jobs.MAX_ATTEMPTS + 1):
                response = self.client.get(WORKS + "/reassess")
                self.assertEqual((response.status_code, response.json()),
                                 (200, {"running": True, "failed": False, "results": {}}))
        self.assertEqual(test_db.count("work_reassessments", "attempts = 0"), 1)
        status = self.client.get(WORKS + "/reassess").json()
        self.assertEqual((status["running"], status["results"]["survey"]["decision"]), (False, "ACTION"))

    def test_restore_failure_does_not_stop_the_job(self):
        """중단된 결과를 되살리다 대화가 쓰이는 중이어도 상태 조회가 500으로 끝나지 않고 재평가를 마친다."""
        from backend.app import db

        self.client.put(JOB, json=POSTING)
        self.model_finds()
        jobs = self.app.state.work_jobs
        with patch.object(jobs, "run"):
            self.add_mine()
        with patch.object(jobs, "recover_results", side_effect=db.ConversationBusy()):
            response = self.client.get(WORKS + "/reassess")
        self.assertEqual(response.status_code, 200)
        status = response.json()
        self.assertEqual((status["running"], status["results"]["survey"]["decision"]), (False, "ACTION"))

    def test_job_that_keeps_dying_ends_as_failed(self):
        """재평가 도중 인스턴스가 계속 꺼져도 같은 재평가를 끝없이 다시 돌리지 않는다(모델 비용 상한)."""
        from contextlib import suppress

        from backend.app.api import work_jobs

        self.client.put(JOB, json=POSTING)
        self.model_finds()
        jobs = self.app.state.work_jobs
        key = (self.client.cookies["proofit_session"], "guest")
        with patch.object(jobs, "run"):
            self.add_mine()

        def dies():
            raise SystemExit  # 함수 시간 한도로 인스턴스가 꺼진 경우. 결과를 저장하지 못한다

        for _ in range(work_jobs.MAX_ATTEMPTS):
            with suppress(SystemExit):
                type(jobs).run(jobs, key, dies)
        status = self.client.get(WORKS + "/reassess").json()
        self.assertEqual((status["running"], status["failed"], status["results"]), (False, True, {}))
        # 사용자가 다시 시도하면 새로 센다
        self.assertEqual(self.client.post(WORKS + "/reassess").status_code, 202)
        status = self.client.get(WORKS + "/reassess").json()
        self.assertEqual((status["running"], status["results"]["survey"]["decision"]), (False, "ACTION"))

    def test_busy_job_is_not_run_twice(self):
        """다른 인스턴스가 돌리는 중이면 상태 조회는 기다리지 않고 지금 상태만 돌려준다."""
        import json

        import psycopg

        self.client.put(JOB, json=POSTING)
        self.model_finds()
        with patch.object(self.app.state.work_jobs, "run"):
            self.add_mine()
        key = json.dumps([self.client.cookies["proofit_session"], "guest"])
        with psycopg.connect(test_db.URL) as other:
            other.execute("select pg_advisory_xact_lock(hashtextextended(%s, 80))", (key,))
            with patch.object(self.app.state, "reassess") as reassess:
                status = self.client.get(WORKS + "/reassess").json()
            reassess.assert_not_called()
        self.assertTrue(status["running"])
        self.assertEqual(self.client.get(WORKS + "/reassess").json()["results"]["survey"]["decision"], "ACTION")

    def test_new_evidence_while_running_runs_again(self):
        """돌던 중에 새 근거가 들어오면(세대 번호가 바뀌면) 끝난 뒤 한 번 더 돈다."""
        jobs, runs = self.app.state.work_jobs, []
        key = (self.client.cookies["proofit_session"], "guest")

        def once():
            runs.append(1)
            if len(runs) == 1:
                jobs.start(key)  # 도는 중에 들어온 요청
            return {}

        jobs.start(key)
        jobs.run(key, once)
        self.assertEqual((len(runs), jobs.status(key).running), (2, False))

    def test_stuck_lock_connection_is_cut_by_the_database(self):
        """잠금을 쥔 인스턴스가 연결을 끊지 않고 멈춰도 DB가 정해진 시간 뒤 끊어 다른 곳이 이어받는다."""
        import json
        import time
        from contextlib import suppress

        import psycopg

        from backend.app.api import work_jobs

        jobs = self.app.state.work_jobs
        key = (self.client.cookies["proofit_session"], "guest")
        name = json.dumps(list(key))
        taken = []

        def once():
            time.sleep(1.5)  # 잠금 연결은 트랜잭션 안에서 쉬고 있다
            with psycopg.connect(test_db.URL) as other:
                taken.append(other.execute("select pg_try_advisory_xact_lock(hashtextextended(%s, 80))",
                                           (name,)).fetchone()[0])
            return {}

        jobs.start(key)
        with patch.object(work_jobs, "HOLD_MS", 500), suppress(psycopg.Error):
            jobs.run(key, once)
        self.assertEqual(taken, [True])

    def test_reset_removes_job_state(self):
        self.client.put(JOB, json=POSTING)
        with patch.object(self.app.state.work_jobs, "run"):
            self.add_mine()
        self.client.delete("/api/session")
        self.assertEqual(test_db.count("work_reassessments"), 0)
