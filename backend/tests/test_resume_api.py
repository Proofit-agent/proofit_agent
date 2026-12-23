import os
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from openai import ContentFilterFinishReasonError, LengthFinishReasonError

from backend.app.agents.resume_review import ResumeReviewError
from backend.app.api.live import create_live_app
from backend.tests.test_resume_review import POSTING, RESUME, sample

PATH = "/api/tools/resume-review"


class ResumeReviewApiTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL="", COOKIE_SECURE="0"))
        self.client = self.enterContext(TestClient(create_live_app()))
        self.payload = {"resume": RESUME, "posting": POSTING}

    def test_session_required_and_result_never_creates_a_posting(self):
        with patch("backend.app.api.resume.review_resume", return_value=sample()) as review:
            self.assertEqual(self.client.post(PATH, json=self.payload).status_code, 401)
            review.assert_not_called()
            self.assertEqual(self.client.post("/api/session").status_code, 200)
            result = self.client.post(PATH, json=self.payload)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertEqual(result.json()["edits"][0]["before"], sample().edits[0].before)
            review.assert_called_once_with(RESUME, POSTING)
            self.assertEqual(self.client.get("/api/users/guest/postings").json(), [])
            self.assertEqual(self.client.get("/api/users/guest/works/portfolio").json(), None)

    def test_invalid_input_is_not_echoed_or_passed_to_model(self):
        self.client.post("/api/session")
        with patch("backend.app.api.resume.review_resume") as review:
            result = self.client.post(PATH, json={"resume": "private material", "posting": " "})
            self.assertEqual(result.status_code, 422)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertNotIn("private material", result.text)
            self.assertEqual(self.client.post(PATH, content=b"x" * 500_000).status_code, 413)
            review.assert_not_called()

    def test_model_failure_is_retryable_and_exposes_no_details(self):
        self.client.post("/api/session")
        with patch("backend.app.api.resume.review_resume", side_effect=ResumeReviewError("private material")):
            result = self.client.post(PATH, json=self.payload)
            self.assertEqual(result.status_code, 503)
            self.assertNotIn("private material", result.text)

    def test_output_limit_and_content_filter_are_503(self):
        """#102 리뷰: 구조화 출력의 길이 초과·콘텐츠 필터 중단은 APIError가 아니지만 500이 아니라 503이다."""
        self.client.post("/api/session")
        for error in (LengthFinishReasonError.__new__(LengthFinishReasonError), ContentFilterFinishReasonError()):
            with self.subTest(error=type(error).__name__), patch("backend.app.api.resume.review_resume", side_effect=error):
                result = self.client.post(PATH, json=self.payload)
                self.assertEqual(result.status_code, 503)
                self.assertEqual(result.headers["cache-control"], "no-store")

    def test_one_review_at_a_time_per_session(self):
        """#102 리뷰: 같은 세션의 두 번째 진단은 첫 진단이 끝날 때까지 429이고, 다른 세션은 막지 않는다."""
        self.client.post("/api/session")
        other = self.enterContext(TestClient(self.client.app))
        other.post("/api/session")
        started, release = threading.Event(), threading.Event()

        def slow(*args):
            started.set()
            release.wait(5)
            return sample()

        with patch("backend.app.api.resume.review_resume", side_effect=slow):
            first = {}
            worker = threading.Thread(target=lambda: first.setdefault("r", self.client.post(PATH, json=self.payload)))
            worker.start()
            self.assertTrue(started.wait(5))
            second = self.client.post(PATH, json=self.payload)
            self.assertEqual((second.status_code, second.headers["cache-control"]), (429, "no-store"))
            started.clear()
            elsewhere = threading.Thread(target=lambda: first.setdefault("o", other.post(PATH, json=self.payload)))
            elsewhere.start()
            self.assertTrue(started.wait(5))
            release.set()
            worker.join(5)
            elsewhere.join(5)
        self.assertEqual((first["r"].status_code, first["o"].status_code), (200, 200))
        with patch("backend.app.api.resume.review_resume", return_value=sample()):
            self.assertEqual(self.client.post(PATH, json=self.payload).status_code, 200)


SAVED = "/api/conversations/guest/p1/resume-review"


def saved_state(statuses=("confirmed",), kinds=("commit",)):
    from contracts import Evidence, Posting, RequirementMatch

    posting = Posting.model_validate({
        "posting_id": "p1", "version": 2, "company": "회사", "position": "PM", "raw_text": POSTING,
        "requirements": [
            {"requirement_id": "r1", "text": "고객 인터뷰 설계 및 분석 경험", "level": "required"},
            {"requirement_id": "r2", "text": "SQL 활용", "level": "preferred"},
        ]})
    evidence = [Evidence(evidence_id=f"e{i}", version="sha", kind=kind, author_id="me", title=f"작업 {i}",
                         excerpt="인터뷰 분류 스크립트", location=f"repo/file.py:{i}", url=None)
                for i, kind in enumerate(kinds)]
    matches = [RequirementMatch(requirement_id="r1", status=status, evidence_ids=[e.evidence_id for e in evidence]
                                + ["made-up"]) for status in statuses]
    return {"posting": posting, "evidence": evidence, "matches": matches}


class SavedPostingResumeReviewTest(unittest.TestCase):
    """#113: 저장 공고 상세에서 이력서만 받아 진단하고, 수정안마다 요건과 본인 근거를 붙인다."""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL="", COOKIE_SECURE="0"))
        self.client = self.enterContext(TestClient(create_live_app()))
        self.client.post("/api/session")

    def post(self, state, resume=RESUME, mine=("me",)):
        from types import SimpleNamespace

        self.client.app.state.conversation_state = lambda session, user, posting: state
        self.client.app.state.profiles = SimpleNamespace(
            get=lambda session, user: SimpleNamespace(confirmed_author_ids=list(mine)))
        with patch("backend.app.api.resume.review_resume", return_value=sample()) as review:
            result = self.client.post(SAVED, json={"resume": resume})
        return result, review

    def test_posting_text_comes_from_saved_conversation_and_evidence_is_attached(self):
        result, review = self.post(saved_state())
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        review.assert_called_once_with(RESUME, POSTING)
        data = result.json()
        self.assertEqual((data["posting_id"], data["posting_version"]), ("p1", 2))
        [support] = data["support"]
        self.assertEqual([(r["requirement_id"], r["status"]) for r in support["requirements"]], [("r1", "confirmed")])
        # 상태에 없는 id(made-up)는 근거로 보이지 않는다
        self.assertEqual([(e["evidence_id"], e["location"]) for e in support["evidence"]], [("e0", "repo/file.py:0")])
        self.assertIsNone(support["add_work"])
        self.assertIsNone(support["metric_to_confirm"])

    def test_without_own_evidence_guides_work_and_metric_instead_of_inventing(self):
        for name, state in (("unverified", saved_state(statuses=("unverified",))),
                            ("team doc and portfolio only", saved_state(kinds=("team_doc", "portfolio"))),
                            ("not evaluated", {**saved_state(), "matches": []})):
            with self.subTest(name):
                support = self.post(state)[0].json()["support"][0]
                self.assertEqual(support["evidence"], [])
                self.assertIn("내 정보에 추가", support["add_work"])
                self.assertEqual(support["metric_to_confirm"], sample().edits[0].metric_to_confirm)
                self.assertEqual(support["requirements"][0]["requirement_id"], "r1")

    def test_teammate_or_unconfirmed_author_is_not_shown_as_own(self):
        """S09: 저장된 판정에 남아 있어도 지금 확인된 본인 작성자가 아니면 근거로 보이지 않는다."""
        for mine in ((), ("teammate",)):
            with self.subTest(mine=mine):
                support = self.post(saved_state(), mine=mine)[0].json()["support"][0]
                self.assertEqual(support["evidence"], [])
                self.assertIn("내 정보에 추가", support["add_work"])

    def test_short_requirement_does_not_match_inside_another_word(self):
        state = saved_state()
        quote = "NoSQL 데이터 모델링"
        state["posting"] = state["posting"].model_copy(update={
            "raw_text": POSTING + "\n" + quote,
            "requirements": [state["posting"].requirements[0].model_copy(update={"text": "SQL"})]})
        edit = sample().edits[0].model_copy(update={"posting_quote": quote})
        from backend.app.api.resume import support_for

        self.assertEqual(support_for(edit, state["posting"], state["matches"], state["evidence"], {"me"}).requirements, [])
        edit = edit.model_copy(update={"posting_quote": "SQL을 활용합니다."})
        self.assertEqual(len(support_for(edit, state["posting"], state["matches"], state["evidence"], {"me"}).requirements), 1)

    def test_quote_without_requirement_says_so(self):
        state = saved_state()
        state["posting"] = state["posting"].model_copy(update={"requirements": state["posting"].requirements[1:]})
        support = self.post(state)[0].json()["support"][0]
        self.assertEqual((support["requirements"], support["evidence"]), ([], []))
        self.assertIn("찾지 못했어요", support["add_work"])

    def test_other_session_posting_is_404_and_model_not_called(self):
        with patch("backend.app.api.resume.review_resume") as review:
            result = self.client.post(SAVED, json={"resume": RESUME})
            self.assertEqual(result.status_code, 404)
            review.assert_not_called()

    def test_body_takes_only_resume_and_is_not_echoed(self):
        self.client.app.state.conversation_state = lambda *args: saved_state()
        with patch("backend.app.api.resume.review_resume") as review:
            for body in ({"resume": "private material", "posting": "x"}, {"resume": " "}):
                result = self.client.post(SAVED, json=body)
                self.assertEqual(result.status_code, 422)
                self.assertNotIn("private material", result.text)
            review.assert_not_called()
