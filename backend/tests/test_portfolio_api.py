"""저장한 공고 상세의 포트폴리오 제안 API(#142). 모델 자리에 가짜를 넣어 API 키 없이 돈다."""
import copy
import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
from openai import APITimeoutError, ContentFilterFinishReasonError

from backend.app.agents.portfolio import PortfolioError
from backend.app.api.live import create_live_app
from backend.tests.test_portfolio import FakeLLM, answer
from contracts import Evidence, Posting, RequirementMatch

PATH = "/api/conversations/guest/p1/portfolio-review"
LLM = "backend.app.agents.portfolio.default_llm"


def work(evidence_id, kind="commit", author_id="me", excerpt="문서를 주제별로 나눔"):
    return Evidence(evidence_id=evidence_id, version="v1", kind=kind, author_id=author_id, title=evidence_id + " 작업",
                    excerpt=excerpt, location="repo/file.py:1", url=None)


def match(requirement_id, status, *evidence_ids, documented=()):
    return RequirementMatch(requirement_id=requirement_id, status=status, evidence_ids=list(evidence_ids),
                            documented_ids=list(documented), note="내부 메모")


def saved(matches, evidence):
    posting = Posting.model_validate({
        "posting_id": "p1", "version": 2, "company": "회사", "position": "개발자", "raw_text": "RAG 구축 경험",
        "requirements": [{"requirement_id": "rag", "text": "RAG 구축 경험", "level": "required"},
                         {"requirement_id": "test", "text": "자동화 테스트 경험", "level": "preferred"},
                         {"requirement_id": "db", "text": "벡터 DB 경험", "level": "required"}]})
    return {"matches": matches, "evidence": evidence, "posting": posting, "done_posting": posting}


class PortfolioReviewApiTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL="", COOKIE_SECURE="0"))
        self.client = self.enterContext(TestClient(create_live_app()))
        self.client.post("/api/session")

    def use(self, state, mine=("me",), profile_evidence=()):
        self.client.app.state.conversation_state = lambda session, user, posting: state
        self.client.app.state.profiles = SimpleNamespace(get=lambda session, user: SimpleNamespace(
            confirmed_author_ids=list(mine), evidence=list(profile_evidence)))

    def post(self, *answers):
        self.llm = FakeLLM(*answers)
        with patch(LLM, return_value=self.llm):
            return self.client.post(PATH)

    def test_suggestions_carry_requirement_and_own_evidence_and_state_is_untouched(self):
        state = saved([match("rag", "confirmed", "RAG"), match("test", "partial", "TEST"), match("db", "unverified")],
                      [work("RAG"), work("TEST")])
        before = copy.deepcopy(state)
        document = work("portfolio", kind="portfolio", author_id="self", excerpt="# 소개\nRAG를 만들었어요.")
        self.use(state, profile_evidence=[document])
        result = self.post(answer(trims=()))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        data = result.json()
        self.assertEqual((data["posting_id"], data["posting_version"], data["has_document"]), ("p1", 2, True))
        self.assertEqual([(s["kind"], s["requirements"][0]["requirement_id"]) for s in data["suggestions"]],
                         [("lead", "rag"), ("undocumented", "rag"), ("undocumented", "test"), ("new_work", "db")])
        lead = data["suggestions"][0]
        self.assertEqual((lead["evidence"][0]["evidence_id"], lead["evidence"][0]["excerpt"]), ("RAG", "문서를 주제별로 나눔"))
        self.assertEqual(lead["requirements"][0]["text"], "RAG 구축 경험")
        self.assertNotIn("내부 메모", result.text)
        self.assertEqual(state, before)
        self.assertEqual(self.client.get("/api/outbox").json(), [])

    def test_without_document_nothing_is_called_undocumented(self):
        self.use(saved([match("rag", "confirmed", "RAG")], [work("RAG")]))
        data = self.post(answer(trims=())).json()
        self.assertFalse(data["has_document"])
        self.assertEqual([s["kind"] for s in data["suggestions"]], ["lead"])

    def test_order_uses_registered_links_and_files(self):
        """링크·파일이 문서 역할을 한다. 문서에 적힌 일부 확인 요건은 강조로 이어지고, 순서에는 파일도 들어간다."""
        material = work("til-1", kind="til", excerpt="# 소개\n테스트를 자동화했어요.")
        state = saved([match("rag", "confirmed", "me/rag@1", documented=["til-1"]),
                       match("test", "partial", "me/test@1", "til-1", documented=["til-1"])],
                      [work("me/rag@1"), work("me/test@1"), material])
        state["evidence"].append(work("me/etc@1"))
        self.use(state, profile_evidence=[material, work("me/etc@1")])
        data = self.post(answer(trims=())).json()
        self.assertTrue(data["has_document"])
        self.assertEqual([(w["title"], [r["status"] for r in w["requirements"]]) for w in data["order"]],
                         [("me/rag", ["confirmed"]), ("me/test", ["partial"]), ("til-1 작업", ["self_reported"]),
                          ("me/etc", [])])
        self.assertEqual([s["kind"] for s in data["suggestions"]], ["lead", "emphasize"])

    def test_material_cut_from_the_document_is_not_emphasized(self):
        """길이 제한으로 빠지거나 잘린 자료에만 적힌 경험을 지금 문서에서 강조하라고 하지 않는다."""
        for old in (work("til-old", kind="til", excerpt="소개\nRAG 설명"),
                    work("portfolio", kind="portfolio", author_id="self", excerpt="소개\nRAG 설명")):
            state = saved([match("rag", "partial", "me/rag@1", documented=[old.evidence_id])], [work("me/rag@1"), old])
            for text, kinds in (("짧은 글", ["lead", "emphasize"]), ("가" * 30_000, ["lead"]),
                                ("가" * 29_994, ["lead"])):  # 마지막은 첫 줄만 담긴다
                with self.subTest(old=old.evidence_id, size=len(text)):
                    self.use(state, profile_evidence=[old, work("til-new", kind="til", excerpt=text)])
                    data = self.post(answer(trims=())).json()
                    self.assertEqual([s["kind"] for s in data["suggestions"]], kinds)

    def test_work_added_after_action_is_marked_as_not_compared(self):
        """ACTION 공고는 새 작업물로 다시 평가하지 않는다. 비교하지 않은 것을 맞지 않는다고 하지 않는다."""
        changed = work("til-1", kind="til")
        state = saved([match("rag", "confirmed", "me/rag@1"), match("test", "self_reported", "til-1", "til-2")],
                      [work("me/rag@1"), work("me/etc@1"), changed, work("til-2", kind="til")])
        renamed = work("til-2", kind="til").model_copy(update={"version": "v2", "title": "새 제목"})
        self.use(state, profile_evidence=[work("me/rag@1"), work("me/etc@1"), work("til-new", kind="til"),
                                          work("me/new@1"), renamed,
                                          changed.model_copy(update={"version": "v2", "excerpt": "고친 글"})])
        data = self.post(answer(trims=())).json()
        self.assertEqual({w["title"]: (len(w["requirements"]), w["compared"]) for w in data["order"]},
                         {"me/rag": (1, True), "me/etc": (0, True), "til-new 작업": (0, False),
                          "me/new": (0, False), "til-1 작업": (0, False), "새 제목": (1, True)})

    def test_only_currently_confirmed_own_work_is_used(self):
        """S09: 팀원 커밋, 팀 문서, 작성자를 모르는 근거는 모델에도 화면에도 가지 않는다."""
        evidence = [work("RAG"), work("MATE", author_id="mate", excerpt="동료의 결제 화면"),
                    work("TEAM", kind="team_doc", author_id=None, excerpt="팀 공용 배포 문서")]
        self.use(saved([match("rag", "confirmed", "RAG", "MATE", "TEAM"), match("test", "confirmed", "MATE")], evidence))
        result = self.post(answer(trims=()))
        self.assertEqual([[e["evidence_id"] for e in s["evidence"]] for s in result.json()["suggestions"]], [["RAG"]])
        for hidden in ("동료의 결제 화면", "팀 공용 배포 문서"):
            self.assertNotIn(hidden, result.text)
            self.assertNotIn(hidden, str(self.llm.calls))

    def test_lost_evidence_is_not_turned_into_a_wrong_suggestion(self):
        """커밋이 빠지고 본인 기록만 남은 확인 판정으로 성과를 앞세우거나 새로 해 보라고 하지 않는다."""
        self.use(saved([match("rag", "confirmed", "MATE", "TIL"), match("db", "unverified")],
                       [work("MATE", author_id="mate"), work("TIL", kind="til")]))
        data = self.post(answer(trims=())).json()
        self.assertEqual([(s["kind"], s["requirements"][0]["requirement_id"]) for s in data["suggestions"]],
                         [("new_work", "db")])

    def test_not_evaluated_is_409_and_unknown_posting_is_404_without_model(self):
        with patch(LLM) as llm:
            self.assertEqual(self.client.post(PATH).status_code, 404)
            self.use(saved([], []))
            self.assertEqual(self.client.post(PATH).status_code, 409)
            llm.assert_not_called()
        self.assertEqual(TestClient(self.client.app).post(PATH).status_code, 401)

    def test_correction_in_progress_does_not_mix_new_text_with_old_judgment(self):
        """S03: 정정 공고를 분석하는 중이면 새 문구에 이전 판정을 붙이지 않고 기다리게 한다."""
        state = saved([match("rag", "confirmed", "RAG")], [work("RAG")])
        old = state["posting"]
        state["posting"] = old.model_copy(update={"version": 3, "requirements": [
            old.requirements[0].model_copy(update={"text": "RAG 운영 경험 5년"}), *old.requirements[1:]]})
        self.use(state)
        with patch(LLM) as llm:
            self.assertEqual(self.client.post(PATH).status_code, 409)
            llm.assert_not_called()

    def test_order_survives_when_the_model_cannot_write_suggestions(self):
        self.use(saved([match("rag", "confirmed", "me/rag@1"), match("db", "unverified")], [work("me/rag@1")]))
        for error in (PortfolioError("private material"), ContentFilterFinishReasonError()):
            with self.subTest(type(error).__name__), patch("backend.app.api.portfolio.write_review", side_effect=error):
                result = self.client.post(PATH)
                self.assertEqual(result.status_code, 200)
                self.assertEqual([w["title"] for w in result.json()["order"]], ["me/rag"])
                self.assertEqual((result.json()["suggestions"], result.json()["suggestions_failed"]), ([], True))
                self.assertNotIn("private material", result.text)
        self.assertFalse(self.post(answer(trims=())).json()["suggestions_failed"])

    def test_timeout_still_shows_work_waiting_to_be_compared(self):
        """맞는 요건이 아직 없어도 비교를 기다리는 작업물이 있으면 오류 대신 그 목록을 보여 준다."""
        self.use(saved([match("db", "unverified")], []), profile_evidence=[work("me/new@1")])
        with patch("backend.app.api.portfolio.write_review", side_effect=APITimeoutError(httpx.Request("POST", "https://example.com"))):
            result = self.client.post(PATH)
        self.assertEqual((result.status_code, [w["compared"] for w in result.json()["order"]]), (200, [False]))

    def test_model_failure_is_retryable_and_hides_details(self):
        self.use(saved([match("db", "unverified")], []))
        for error in (PortfolioError("private material"), ContentFilterFinishReasonError()):
            with self.subTest(type(error).__name__), patch("backend.app.api.portfolio.write_review", side_effect=error):
                result = self.client.post(PATH)
                self.assertEqual((result.status_code, result.headers["cache-control"]), (503, "no-store"))
                self.assertNotIn("private material", result.text)
        self.assertEqual(self.post(answer(trims=())).status_code, 200)

    def test_one_review_at_a_time_per_session(self):
        self.use(saved([match("rag", "confirmed", "RAG")], [work("RAG")]))
        started, release, first = threading.Event(), threading.Event(), {}

        def slow(messages):
            started.set()
            release.wait(5)
            return answer(trims=())(messages)

        with patch(LLM, return_value=FakeLLM(slow)):
            worker = threading.Thread(target=lambda: first.setdefault("r", self.client.post(PATH)))
            worker.start()
            self.assertTrue(started.wait(5))
            self.assertEqual(self.client.post(PATH).status_code, 429)
            release.set()
            worker.join(5)
        self.assertEqual(first["r"].status_code, 200)


if __name__ == "__main__":
    unittest.main()
