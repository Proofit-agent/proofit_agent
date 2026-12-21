import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from backend.app.agents import roadmap
from backend.tests.test_judgment_changes import match, posting


class RoadmapTest(unittest.TestCase):
    def test_unique_jobs_and_sources(self):
        one = posting("Docker", "도커", "Redis")
        two = posting("Docker 배포").model_copy(update={"posting_id": "b"})
        expired = one.model_copy(update={"posting_id": "x", "deadline": datetime(2020, 1, 1, tzinfo=timezone.utc)})
        states = {"p": {"done_posting": one, "matches": [match("Docker", "self_reported"),
                  match("도커", "unverified"), match("Redis", "confirmed")]},
                  "b": {"done_posting": two, "matches": [match("Docker 배포", "partial")]}}
        result = roadmap.topics([one, two, expired], states.get)
        [topic] = result["topics"]
        self.assertEqual((topic["title"], topic["count"], topic["required"]), ("Docker", 2, 2))
        self.assertEqual(len(topic["sources"]), 3)
        self.assertEqual(result["active"], 2)
        self.assertEqual(result, roadmap.topics([two, one], states.get))
        states["b"]["matches"] = [match("Docker 배포", "confirmed")]
        changed = roadmap.topics([one, two], states.get)["topics"][0]
        self.assertEqual(changed["count"], 1)
        self.assertNotEqual(topic["id"], changed["id"])
        states["p"]["posting"] = one.model_copy(update={"version": 2})
        self.assertEqual(roadmap.topics([one], states.get)["pending"], 1)

    def test_incomplete_and_refresh_scope(self):
        for job in (posting(), posting("React")):
            state = {"done_posting": job, "matches": []}
            self.assertEqual(roadmap.topics([job], lambda _: state)["incomplete"], 1)
        job = posting("Python 경력 3년", "2026년 React")
        state = {"done_posting": job, "matches": [match(r.requirement_id, "partial") for r in job.requirements]}
        for held in (True, False):
            state["held"] = held
            groups = roadmap.topics([job], lambda _: state)["topics"]
            self.assertEqual({g["title"] for g in groups if not g["credential"]}, {"Python", "React"})
            self.assertEqual(sum(g["credential"] for g in groups), 1)
            self.assertTrue(all(g["sources"][0]["auto_refresh"] == held for g in groups))

    def test_deep_agent_with_mock_model(self):
        from backend.tests.test_fit_search import FakeModel, call

        model = FakeModel(responses=[call("Plan", project="컨테이너 배포",
                          steps=["이미지 생성", "실행 확인"], evidence="Dockerfile과 실행 로그")])
        with patch.object(roadmap, "default_llm", return_value=model):
            result = roadmap.generate({"title": "Docker", "sources": [
                {"text": "Docker 경험", "status": "partial", "company": "hidden-company"}]})
        self.assertEqual(result["project"], "컨테이너 배포")
        self.assertNotIn("hidden-company", str(model.seen))

    def test_credentials_and_model_failure(self):
        job = posting("학사", "Python")
        state = {"done_posting": job, "matches": [match(k, "unverified") for k in ("학사", "Python")]}
        groups = roadmap.topics([job], lambda _: state)["topics"]
        with patch.object(roadmap, "generate", side_effect=ValueError) as generate:
            for group in groups:
                expected = "document" if group["title"].startswith("학사") else "fallback"
                self.assertEqual(roadmap.plan(group)["kind"], expected)
            generate.assert_called_once()
