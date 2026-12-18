import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.agents.interview import InterviewError, InterviewInput, Prompt, Review, conduct, materials
from backend.app.api.live import create_live_app
from backend.app.services.profiles import Profile
from backend.app.tools.interview_company import official_domain, research
from contracts import Evidence, Posting


def posting():
    return Posting(posting_id="demo", company="예시 기업", position="검색 개발", version=2,
                   requirements=[], raw_text="검색 서비스 API 개발")


def item(key, kind, author, text):
    return Evidence(evidence_id=key, kind=kind, version="v", author_id=author, title=key, excerpt=text, location="source")


def profile():
    return Profile(confirmed_author_ids=["mine"], evidence=[
        item("code", "commit", "mine", "검색 API 구현"),
        item("team", "team_doc", "mine", "팀 비공개 내용"),
        item("other", "commit", "other", "타인의 성과"),
        item("unknown", "pr", None, "미확인 작성자"),
        item("portfolio", "portfolio", "self", "검색 대시보드"),
    ])


class InterviewTest(unittest.TestCase):
    def test_source_boundary(self):
        result = materials({"posting": posting()}, profile(), InterviewInput(version=2, resume="이력서 내용"))
        self.assertEqual(set(result), {"job", "portfolio", "work0", "resume"})
        self.assertIn("검색 API 구현", result["work0"][1])
        self.assertIn("진술", result["portfolio"][0])

    def test_complete_session(self):
        history = []
        model = Mock()
        call = model.with_structured_output.return_value.invoke
        for i, (key, quote) in enumerate([
            ("company", "고객 중심"), ("last", "지원 동기"), ("work0", "검색 API 구현"),
            ("last", "코드 리뷰"), ("portfolio", "검색 대시보드"), ("last", "오류 수정"),
        ]):
            body = InterviewInput(version=2, history=history, resume="검색 프로젝트", company_notes="고객 중심")
            call.return_value = Prompt(question=f"질문 {chr(65+i)}?", source_id=key, quote=quote)
            result = conduct({"posting": posting()}, profile(), body, model)
            self.assertEqual(result["follow_up"], bool(i % 2))
            data = json.loads(call.call_args.args[0][1][1])
            self.assertEqual(data["history"], history)
            self.assertIn("검색 프로젝트", data["sources"]["resume"])
            history.append({"question": result["question"], "answer": ["지원 동기", "가치", "코드 리뷰",
                                                                       "검토", "오류 수정", "재현"][i]})
        call.return_value = Review(strength="사례", improvement="검증", practice="연습", answer_quote="오류 수정")
        body = InterviewInput(version=2, history=history)
        self.assertEqual(conduct({"posting": posting()}, profile(), body, model)["report"]["strength"], "사례")
        self.assertEqual(len(json.loads(call.call_args.args[0][1][1])["history"]), 6)
        call.return_value.answer_quote = "없는 답변"
        with self.assertRaises(InterviewError):
            conduct({"posting": posting()}, profile(), body, model)

    def test_ungrounded_and_stale_replies_fail_closed(self):
        for quote, question in [("없는 자료", "구현 방법은?"), ("검색", "성과가 85%인가요?"), ("검색", "이유는?")]:
            model = Mock()
            model.with_structured_output.return_value.invoke.return_value = Prompt(
                question=question, source_id="last", quote=quote)
            body = InterviewInput(version=2, history=[{"question": "이유는?", "answer": "검색"}])
            with self.assertRaises(InterviewError):
                conduct({"posting": posting()}, profile(), body, model)

    def test_official_sources_only(self):
        self.assertEqual(official_domain("greenhouse-krafton-22", "malicious.example"), "krafton.com")
        self.assertEqual(official_domain("demo", "https://example.com/path?query"), "example.com")
        with self.assertRaises(ValueError):
            official_domain("demo", "https://user@example.com")
        client = Mock()
        citation = SimpleNamespace(type="url_citation", url="https://news.example.com/post")
        part = SimpleNamespace(type="output_text", text="기업의 방향", annotations=[citation])
        client.responses.create.return_value.output = [SimpleNamespace(type="message", content=[part])]
        self.assertEqual(research("example.com", client)["links"], [citation.url])
        self.assertFalse(client.responses.create.call_args.kwargs["store"])
        citation.url = "https://fakeexample.com/"
        self.assertFalse(research("example.com", client)["summary"])
        part.annotations = []
        self.assertFalse(research("example.com", client)["summary"])


class InterviewApiTest(unittest.TestCase):
    def test_session_version_validation_and_privacy(self):
        with patch.dict(os.environ, DATABASE_URL="", COOKIE_SECURE="0"):
            app = create_live_app()
        path = "/api/conversations/guest/demo/interview"
        with TestClient(app) as client, patch("backend.app.api.interview.conduct") as generate:
            self.assertEqual(client.post(path, json={"version": 2}).status_code, 401)
            client.post("/api/session")
            self.assertEqual(client.post(path, json={"version": 2}).status_code, 404)
            app.state.conversation_state = Mock(return_value={"posting": posting()})
            self.assertEqual(client.get(path + "/options").status_code, 200)
            self.assertEqual(client.post(path, json={"version": 1}).status_code, 409)
            invalid = client.post(path, json={"version": 2, "resume": "private", "history": [{}]})
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn("private", invalid.text)
            generate.assert_not_called()
            generate.return_value = {"question": "질문"}
            response = client.post(path, json={"version": 2})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            app.state.conversation_state.side_effect = [{"posting": posting()}, HTTPException(404)]
            self.assertEqual(client.post(path, json={"version": 2}).status_code, 404)
