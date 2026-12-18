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
