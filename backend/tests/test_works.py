"""작업물 추가(S08, S09): GitHub 링크와 TIL을 본인 근거로 등록하고 재평가 사건을 만든다. GitHub는 흉내 낸다."""
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from unittest import mock

import httpx

from backend.app.agents.experience import experience_agent
from backend.app.agents.fake import FAKE_AGENTS
from backend.app.graph.orchestrator import Orchestrator, memory_checkpointer
from backend.app.graph.reassessment import reassessment_agent
from backend.app.services import works
from backend.app.services.outbox import MemoryOutbox
from backend.app.services.profiles import MemoryProfiles
from backend.app.services.works import SELF, Works
from backend.app.tools.github import GitHub, GitHubError
from backend.tests.test_github import commit
from backend.tests.test_reassessment import EXAMPLE_TERMS, USER
from contracts import Decision, Event, EventType, EvidenceKind, SourceType, hash_evidence

REPO = "https://github.com/team/app"
NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)
ME, MATE = {"id": 1, "login": "me"}, {"id": 2, "login": "mate"}


def github(commits, requests=None):
    routes = {"/repos/team/app": {"private": False, "full_name": "team/app"}, "/repos/team/app/commits": commits}
    routes |= {f"/repos/team/app/commits/{c['sha']}": c for c in commits}

    def handle(request):
        if requests is not None:
            requests.append(request.url.path)
        answer = routes.get(request.url.path)
        return httpx.Response(404) if answer is None else httpx.Response(200, json=answer)

    return GitHub(transport=httpx.MockTransport(handle))


class WorksTest(unittest.TestCase):
    def setUp(self):
        self.team = commit("a", "docs: 팀 README", account=MATE, email="mate@example.com", name="팀원")
        self.unknown = commit("c", "feat: 이름만 같은 사람", email="", name="나")
        self.mine = commit("b", "feat: 문서 처리", account=ME, files=[{"filename": "chunk.py", "patch": (
            "@@ -0,0 +1,3 @@\n+def chunk():\n+    # 관련 모델·모델군 제목 기준 청킹\n+    return 1")}])
        self.requests = []
        self.profiles = MemoryProfiles()
        self.works = Works(self.profiles, github([self.team, self.mine, self.unknown], self.requests), lambda: NOW)

    def me(self):
        return next(a.author_id for a in self.works.preview(REPO).authors if a.label == "me")

    def test_preview_lists_authors_without_email(self):
        preview = self.works.preview(REPO)
        self.assertEqual(preview.repo, "team/app")
        self.assertEqual(sorted(a.commits for a in preview.authors), [1, 1])  # 작성자 미확인은 고를 수 없다
        self.assertNotIn("@", repr(preview))

    def test_preview_of_commit_link_shows_that_commit(self):
        preview = self.works.preview(f"{REPO}/commit/{self.mine['sha']}")
        self.assertEqual([(a.label, a.commits) for a in preview.authors], [("me", 1)])

    def test_only_chosen_author_becomes_evidence(self):
        """S09: 팀원 커밋과 작성자 미확인 커밋은 근거가 되지 않는다."""
        me = self.me()
        added = self.works.add_github("s", USER, REPO, [me])
        profile = self.profiles.get("s", USER)
        self.assertEqual(added.evidence_ids, [f"team/app@{self.mine['sha']}"])
        self.assertEqual([e.author_id for e in profile.evidence], [me])
        self.assertEqual(profile.confirmed_author_ids, [me])
        self.assertEqual(added.evidence_hash, hash_evidence(profile.evidence))
        self.assertNotIn(f"/repos/team/app/commits/{self.team['sha']}", self.requests)  # 팀원 커밋은 받지도 않는다

    def test_same_link_again_adds_nothing(self):
        me = self.me()
        self.works.add_github("s", USER, REPO, [me])
        again = self.works.add_github("s", USER, REPO, [me])
        self.assertEqual((again.evidence_ids, again.left), ([], 0))
        with self.assertRaises(ValueError):
            self.works.event("s", USER, "edu-ai-service", 1, again)

    def test_author_must_be_chosen(self):
        for chosen in ([], [""], [SELF], ["github:999"]):
            with self.subTest(chosen), self.assertRaises(GitHubError):
                self.works.add_github("s", USER, REPO, chosen)
        self.assertEqual(self.profiles.get("s", USER).confirmed_author_ids, [])

    def test_author_not_in_link_is_not_saved(self):
        """#56 리뷰: 목록에 없던 작성자 ID를 함께 보내도 본인 작성자로 남지 않는다."""
        me = self.me()
        self.works.add_github("s", USER, REPO, [me, "github:999"])
        self.assertEqual(self.profiles.get("s", USER).confirmed_author_ids, [me])

    def test_commits_over_limit_are_left_for_next_time(self):
        more = [commit(c, f"feat: {c}", account=ME) for c in "def"]
        app = Works(self.profiles, github(more), lambda: NOW)
        me = app.preview(REPO).authors[0].author_id
        with mock.patch.object(works, "MAX_PICKED", 2):
            first = app.add_github("s", USER, REPO, [me])
            second = app.add_github("s", USER, REPO, [me])
        self.assertEqual((len(first.evidence_ids), first.left), (2, 1))
        self.assertEqual((second.evidence_ids, second.left), ([f"team/app@{'f' * 40}"], 0))

    def test_til_is_self_evidence(self):
        added = self.works.add_til("s", USER, " 인지 부하 정리 ", "인지 부하 이론을 강의 자료 청킹에 적용했다\n")
        profile = self.profiles.get("s", USER)
        [item] = profile.evidence
        self.assertEqual((item.kind, item.author_id, item.title, item.excerpt),
                         (EvidenceKind.TIL, SELF, "인지 부하 정리", "인지 부하 이론을 강의 자료 청킹에 적용했다"))
        self.assertEqual(added.evidence_ids, [item.evidence_id])
        self.assertEqual(profile.confirmed_author_ids, [SELF])
        self.assertEqual(self.works.add_til("s", USER, "인지 부하 정리", "인지 부하 이론을 강의 자료 청킹에 적용했다").evidence_ids,
                         [])

    def test_til_title_change_updates_same_evidence(self):
        """#56 리뷰: 본문이 같고 제목만 바꾸면 같은 근거가 새 버전으로 바뀐다."""
        first = self.works.add_til("s", USER, "첫 제목", "본문")
        renamed = self.works.add_til("s", USER, "고친 제목", "본문")
        self.assertEqual(renamed.evidence_ids, first.evidence_ids)
        self.assertNotEqual(renamed.evidence_hash, first.evidence_hash)
        self.assertEqual([e.title for e in self.profiles.get("s", USER).evidence], ["고친 제목"])

    def test_til_needs_title_and_text_within_limit(self):
        for title, text in (("", "본문"), ("제목", "  "), ("제목", "가" * (works.MAX_TIL + 1))):
            with self.subTest(title=title, size=len(text)), self.assertRaises(ValueError):
                self.works.add_til("s", USER, title, text)
        self.assertEqual(self.profiles.get("s", USER).evidence, [])

    def test_portfolio_is_one_document_and_not_evidence(self):
        """#67: 제출용 포트폴리오는 사용자마다 한 편이다. 다시 붙여넣으면 새 버전으로 바뀌고, 근거 해시는 그대로다."""
        self.works.add_til("s", USER, "작업 일지", "설문 응답을 집계했다")
        before = hash_evidence(self.profiles.get("s", USER).evidence)
        self.assertTrue(self.works.add_portfolio("s", USER, " 제출용 포트폴리오 ", "## 프로젝트\n설문 집계를 맡았다\n"))
        saved = self.works.portfolio("s", USER)
        self.assertEqual((saved.kind, saved.author_id, saved.title, saved.excerpt),
                         (EvidenceKind.PORTFOLIO, SELF, "제출용 포트폴리오", "## 프로젝트\n설문 집계를 맡았다"))
        self.assertFalse(self.works.add_portfolio("s", USER, "제출용 포트폴리오", "## 프로젝트\n설문 집계를 맡았다"))
        self.assertTrue(self.works.add_portfolio("s", USER, "고친 포트폴리오", "## 프로젝트\n설문 집계와 시각화를 맡았다"))
        evidence = self.profiles.get("s", USER).evidence
        self.assertEqual([e.title for e in evidence if e.kind == EvidenceKind.PORTFOLIO], ["고친 포트폴리오"])
        self.assertEqual(hash_evidence(evidence), before)  # 근거가 아니라서 재평가할 일이 없다
        self.assertIsNone(self.works.portfolio("other", USER))

    def test_portfolio_needs_title_and_text_within_limit(self):
        for title, text in (("", "본문"), ("제목", "  "), ("제목", "가" * (works.MAX_PORTFOLIO + 1))):
            with self.subTest(title=title, size=len(text)), self.assertRaises(ValueError):
                self.works.add_portfolio("s", USER, title, text)
        self.assertIsNone(self.works.portfolio("s", USER))

    def test_sessions_are_separate(self):
        self.works.add_til("s", USER, "제목", "본문")
        self.assertEqual(self.profiles.get("other", USER).evidence, [])

    def test_event_id_is_same_for_same_content(self):
        added = self.works.add_til("s", USER, "제목", "본문")
        first, again = (self.works.event("s", USER, "edu-ai-service", 1, added) for _ in range(2))
        self.assertEqual(first, again)
        self.assertNotEqual(first.event_id, self.works.event("s", USER, "edu-ai-service", 2, added).event_id)
        self.assertNotEqual(first.event_id, self.works.event("s", USER, "other-job", 1, added).event_id)
        self.assertEqual((first.evidence_ids, first.received_at), (added.evidence_ids, NOW))

    def test_s08_added_commit_turns_hold_into_action(self):
        """S08: 팀원 커밋만 있을 때 보류였던 공고가, 작업물 추가로 만든 사건에서 ACTION이 되고 다시 보내면 SILENT다."""
        outbox = MemoryOutbox()
        app = Orchestrator(replace(FAKE_AGENTS, experience=experience_agent(self.profiles),
                                   fit=reassessment_agent(self.profiles, EXAMPLE_TERMS)), outbox, memory_checkpointer())
        me = self.me()
        self.works.add_til("s", USER, "메모", "회의 메모")  # 근거는 있지만 요건과 관계없다
        posting = Event(event_id="posting", type=EventType.POSTING_RECEIVED, session_id="s", user_id=USER,
                        posting_id="edu-ai-service", posting_version=1, received_at=NOW,
                        evidence_hash=hash_evidence(self.profiles.get("s", USER).evidence))
        self.assertEqual(app.handle(posting).decision, Decision.HOLD)

        added = self.works.add_github("s", USER, REPO, [me])
        event = self.works.event("s", USER, "edu-ai-service", 1, added)
        action = app.handle(event)
        self.assertEqual(action.decision, Decision.ACTION)
        quotes = [(c.source_id, c.quote) for c in action.citations if c.source_type == SourceType.EVIDENCE]
        self.assertIn((added.evidence_ids[0], "    # 관련 모델·모델군 제목 기준 청킹"), quotes)
        self.assertEqual(app.handle(event).decision, Decision.SILENT)
        self.assertEqual(outbox.list("s"), [])


if __name__ == "__main__":
    unittest.main()
