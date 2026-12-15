from dataclasses import replace
from datetime import datetime, timezone
from unittest import TestCase

import httpx

from backend.app.agents.experience import experience_agent
from backend.app.agents.fake import FAKE_AGENTS, example_event
from backend.app.graph.orchestrator import Orchestrator, memory_checkpointer
from backend.app.graph.reassessment import reassess, reassessment_agent
from backend.app.services.profiles import MemoryProfiles, Profile
from backend.app.tools.github import GitHub, authors, parse_link
from backend.tests.test_github import commit
from backend.tests.test_orchestrator import OrchestratorTest
from backend.app.services.outbox import MemoryOutbox
from contracts.event import Event, EventType
from contracts.response import ApprovalRequest, ApprovalStatus, Decision, MatchStatus, SourceType
from contracts.state import Evidence, EvidenceKind, Posting, Preparation, Requirement, RequirementLevel, hash_evidence


class ReassessmentTest(TestCase):
    def setUp(self):
        self.requirement = Requirement(
            requirement_id="preprocessing", text="RAG 자료를 전처리합니다.", level=RequirementLevel.REQUIRED,
        )
        self.posting = Posting(
            posting_id="synthetic-rag", version=1, company="가상 기업",
            position="AI 서비스 엔지니어", requirements=[self.requirement], raw_text=self.requirement.text,
        )
        self.team_doc = self.evidence("readme", "candidate", EvidenceKind.TEAM_DOC)
        self.teammate = self.evidence("teammate", "other", EvidenceKind.COMMIT)
        self.til = self.evidence("til", "candidate", EvidenceKind.TIL)
        self.commit = self.evidence("chunking", "candidate", EvidenceKind.COMMIT)

    def evidence(self, key, author, kind):
        return Evidence(
            evidence_id=key, version="test-v1", kind=kind, author_id=author,
            title=key, excerpt="문서를 주제 단위로 청킹하는 함수를 구현했습니다.", location="chunk.py:10",
        )

    def evaluate(self, items, *, newly_added=(), previous=(), preferred=None, posting_version=None,
                 changed_ids=None, preparation=None, event_id=None):
        event = Event(
            event_id=event_id or ("test-add" if newly_added else "test-post"),
            type=EventType.EVIDENCE_ADDED if newly_added else EventType.POSTING_RECEIVED,
            session_id="synthetic-session", user_id="candidate",
            posting_id=self.posting.posting_id, posting_version=posting_version or self.posting.version,
            evidence_ids=list(newly_added), evidence_hash=hash_evidence(items),
            received_at=datetime(2026, 12, 14, tzinfo=timezone.utc),
        )
        state = {"event": event, "posting": self.posting, "evidence": items}
        if changed_ids is not None:
            state["changed_requirement_ids"] = changed_ids
        if preparation is not None:
            state["preparation"] = preparation
        return reassess(
            state,
            preferred_positions=preferred if preferred is not None else [self.posting.position],
            verified_author_ids=["candidate"],
            requirement_terms={"preprocessing": ["주제 단위로 청킹"]},
            previous_evidence=previous,
        )

    def test_s08_same_posting_hold_action_silent(self):
        before = [self.team_doc, self.teammate]
        hold = self.evaluate(before, changed_ids=["preprocessing"])
        self.assertEqual(hold["decision"], Decision.HOLD)
        self.assertTrue(hold["ask_user"])
        self.assertEqual(hold["matches"][0].status, MatchStatus.UNVERIFIED)

        after = [*before, self.commit]
        action = self.evaluate(after, newly_added=["chunking"], previous=before, changed_ids=[])
        self.assertEqual(action["decision"], Decision.ACTION)
        self.assertEqual(action["matches"][0].status, MatchStatus.PARTIAL)
        self.assertEqual(action["matches"][0].evidence_ids, ["chunking"])
        posting, evidence = action["citations"]
        self.assertEqual((posting.source_type, posting.source_version, posting.quote),
                         (SourceType.POSTING, "1", self.requirement.text))
        self.assertEqual((evidence.source_id, evidence.quote), ("chunking", self.commit.excerpt))

        duplicate = self.evaluate(after, newly_added=["chunking"], previous=after, changed_ids=[])
        self.assertEqual(duplicate["decision"], Decision.SILENT)
        self.assertEqual(duplicate["citations"], [])

    def test_s08_combined_evidence_cites_the_matching_code_line(self):
        code_line = "# 문서를 주제 단위로 청킹하는 함수를 구현했습니다."
        evidence = self.commit.model_copy(update={
            "excerpt": "feat: 새 문서 처리기\n" + code_line + "\n    return chunks",
            "location": "커밋 메시지, chunk.py:10,15",
        })
        result = self.evaluate([evidence], newly_added=["chunking"], changed_ids=[])
        self.assertEqual(result["decision"], Decision.ACTION)
        self.assertEqual(
            [(citation.location, citation.quote) for citation in result["citations"]
             if citation.source_type == SourceType.EVIDENCE],
            [("chunk.py:10", code_line)],
        )

    def test_s08_cites_each_matching_line_from_github_ranges_and_files(self):
        first = "# 문서를 주제 단위로 청킹합니다."
        second = "    # 기존 문서도 주제 단위로 청킹합니다."
        third = "# 긴 문서를 주제 단위로 청킹합니다."
        cases = (
            (
                "커밋 메시지, chunk.py:10-11",
                [first, second],
                [("chunk.py:10", first), ("chunk.py:11", second)],
            ),
            (
                "커밋 메시지, chunk.py:10, parser.py:20-21,25",
                [first, "def parse_document():", second, third],
                [("chunk.py:10", first), ("parser.py:21", second), ("parser.py:25", third)],
            ),
        )
        for location, code_lines, expected in cases:
            with self.subTest(location=location):
                evidence = self.commit.model_copy(update={
                    "excerpt": "\n".join(["feat: 문서 처리기", *code_lines]),
                    "location": location,
                })
                result = self.evaluate([evidence], newly_added=["chunking"], changed_ids=[])
                self.assertEqual(result["decision"], Decision.ACTION)
                self.assertEqual(
                    [(citation.location, citation.quote) for citation in result["citations"]
                     if citation.source_type == SourceType.EVIDENCE],
                    expected,
                )

    def test_s02_duplicate_and_older_postings_are_silent_with_usable_evidence(self):
        self.posting = self.posting.model_copy(update={"version": 2})
        first = self.evaluate([self.commit], changed_ids=["preprocessing"])
        self.assertEqual(first["decision"], Decision.ACTION)

        for version in (2, 1):
            with self.subTest(version=version):
                result = self.evaluate(
                    [self.commit], changed_ids=[], posting_version=version, event_id=f"repeat-{version}",
                )
                self.assertEqual(result["decision"], Decision.SILENT)
                self.assertEqual(result["citations"], [])
                self.assertIsNone(result["ask_user"])

    def test_correction_checks_only_changed_requirements(self):
        new_requirement = Requirement(
            requirement_id="monitoring", text="운영 지표를 확인합니다.", level=RequirementLevel.REQUIRED,
        )
        self.posting = self.posting.model_copy(update={
            "version": 2,
            "requirements": [self.requirement, new_requirement],
            "raw_text": self.requirement.text + "\n" + new_requirement.text,
        })
        hold = self.evaluate([self.commit], changed_ids=["monitoring"])
        self.assertEqual(hold["decision"], Decision.HOLD)
        self.assertEqual(hold["citations"], [])

        preparation = Preparation(practice_done=["monitoring"], document_done=["monitoring"])
        silent = self.evaluate([self.commit], changed_ids=["monitoring"], preparation=preparation)
        self.assertEqual(silent["decision"], Decision.SILENT)
        self.assertEqual(silent["citations"], [])

    def test_til_is_self_reported_and_preference_limits_candidates(self):
        result = self.evaluate([self.til])
        self.assertEqual(result["decision"], Decision.HOLD)
        self.assertEqual(result["matches"][0].status, MatchStatus.SELF_REPORTED)
        result = self.evaluate([self.commit], preferred=["백엔드 엔지니어"])
        self.assertEqual(result["decision"], Decision.SILENT)
        self.assertEqual(result["citations"], [])


# 예제 근거용 검색어. 모델 판단으로 바꾸기 전까지만 쓴다
EXAMPLE_TERMS = {
    "llm-eval": ["계산 검증에 단위·조건 확인", "평가기 자동 채점"],
    "ops-monitoring": ["요청별 서버 기록", "토큰/문항"],
    "rag-pipeline": ["관련 모델·모델군 제목 기준 청킹", "선 없는 사양표를 행 단위로 복원"],
}


class ReassessmentIntegrationTest(TestCase):
    def setUp(self):
        self.outbox = MemoryOutbox()
        self.previous_evidence = ()

    def make(self, **agents):
        return Orchestrator(replace(FAKE_AGENTS, fit=self.fit, **agents), self.outbox, memory_checkpointer())

    def fit(self, state):
        return reassess(
            state,
            preferred_positions=[],
            verified_author_ids=["author-01"],
            requirement_terms=EXAMPLE_TERMS,
            previous_evidence=self.previous_evidence,
            document_only_requirement_ids=["project-docs"],
        )

    def test_s03_evidence_event_checks_new_posting_with_existing_evidence(self):
        app = self.make()
        user, job = "A", "learning-agent-junior"
        before = app.handle(example_event("v2", user, job, 2, ("RAG-CALC",)))
        self.assertEqual(before.decision, Decision.ACTION)
        state = app.state("session-1", user, job)
        self.previous_evidence = state["evidence"]
        old = state["approval"]

        revised = app.handle(example_event("v3", user, job, 3, ("RAG-CALC",)))
        self.assertEqual(revised.decision, Decision.ACTION)
        self.assertIn("RAG-LOG", [citation.source_id for citation in revised.citations])
        self.assertEqual(app.state("session-1", user, job)["pack"].posting_version, 3)
        request = ApprovalRequest(approval_id=old.approval_id, document_hash=old.document_hash, approve=True)
        self.assertEqual(app.answer("session-1", user, job, request).status, ApprovalStatus.INVALIDATED)
        self.assertEqual(self.outbox.list("session-1"), [])

    def test_s03_late_new_evidence_is_evaluated_against_latest_posting(self):
        app = self.make()
        user, job = "A-start", "learning-agent-junior"
        before = app.handle(example_event("v3", user, job, 3))
        self.assertEqual(before.decision, Decision.HOLD)
        self.previous_evidence = app.state("session-1", user, job)["evidence"]

        added = ("RAG-LOG",)
        action = app.handle(example_event("late-v2", user, job, 2, added))
        self.assertEqual(action.decision, Decision.ACTION)
        self.assertIn("RAG-LOG", [citation.source_id for citation in action.citations])
        self.assertEqual(app.state("session-1", user, job)["pack"].posting_version, 3)
        for version in (2, 3):
            duplicate = app.handle(example_event(f"repeat-v{version}", user, job, version, added))
            self.assertEqual(duplicate.decision, Decision.SILENT)
            self.assertIsNone(duplicate.pack_id)
        self.assertEqual(app.state("session-1", user, job)["pack"].pack_id, action.pack_id)

    def test_s05_completed_document_only_requirement_needs_no_practice(self):
        job = "learning-agent-junior"
        action = self.make().handle(example_event("v2", "A-docs", job, 2))
        self.assertEqual(action.decision, Decision.ACTION)
        self.assertIsNone(action.approval_status)

        def practiced(state):
            result = FAKE_AGENTS.experience(state)
            result["preparation"] = result["preparation"].model_copy(update={"practice_done": ["llm-eval"]})
            return result

        app = self.make(experience=practiced)
        self.assertEqual(app.handle(example_event("v2", "A-docs", job, 2)).decision, Decision.SILENT)
        self.assertEqual(self.make().handle(example_event("v2", "B", job, 2)).decision, Decision.SILENT)

    def test_s08_registered_evidence_can_include_filtered_team_sources(self):
        app = self.make()
        user, job = "A-start", "edu-ai-service"
        hold = app.handle(example_event("initial", user, job, 1))
        self.assertEqual(hold.decision, Decision.HOLD)
        self.assertEqual(app.state("session-1", user, job)["evidence"], [])

        added = ("RAG-CHUNK", "RAG-TABLE")
        action = app.handle(example_event("added", user, job, 1, added))
        self.assertEqual(action.decision, Decision.ACTION)
        self.assertEqual(
            {(citation.source_id, citation.location, citation.quote) for citation in action.citations
             if citation.source_type == SourceType.EVIDENCE},
            {
                ("RAG-CHUNK", "커밋 메시지", "feat: 관련 모델·모델군 제목 기준 청킹과 적용 모델 태깅"),
                ("RAG-TABLE", "커밋 메시지", "feat: 선 없는 사양표를 행 단위로 복원하고 칸별 모델 범위 적용"),
            },
        )
        repeat = app.handle(example_event("repeat", user, job, 1, added))
        self.assertEqual(repeat.decision, Decision.SILENT)
        self.assertIsNone(repeat.pack_id)
        self.assertEqual(app.state("session-1", user, job)["pack"].pack_id, action.pack_id)
        self.assertEqual(self.outbox.list("session-1"), [])

    def test_answer_key_with_reassessment(self):
        """D1~D9: 적합도 자리에 이 코드를 넣어도 판단, 인용, 승인 여부가 정답지와 같다."""
        suite = OrchestratorTest("test_decisions_match_answer_key")
        suite.make = lambda **agents: Orchestrator(replace(FAKE_AGENTS, fit=self.fit, **agents), suite.outbox,
                                                   suite.saver)
        suite.test_decisions_match_answer_key()


USER = "A-start"  # 가짜 지원 전략이 예제 사용자의 이력서 문장을 읽는다


class GitHubToFitTest(TestCase):
    """S08·S09: GitHub에서 가져온 근거가 작성자 확인을 거쳐 같은 공고의 판단을 바꾼다."""

    def setUp(self):
        self.team = commit("a", "docs: 팀 README", email="mate@example.com", name="팀원", files=[
            {"filename": "README.md", "patch": "@@ -0,0 +1 @@\n+관련 모델·모델군 제목 기준 청킹을 씁니다"}])
        self.mine = commit("b", "feat: 문서 처리", files=[{"filename": "chunk.py", "patch": (
            "@@ -0,0 +1,3 @@\n+def chunk():\n+    # 관련 모델·모델군 제목 기준 청킹\n+    return 1")}])
        routes = {f"/repos/team/app/commits/{c['sha']}": c for c in (self.team, self.mine)}
        routes |= {"/repos/team/app": {"private": False, "full_name": "team/app"},
                   "/repos/team/app/commits": [self.team, self.mine]}
        self.github = GitHub(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=routes[request.url.path])))
        self.profiles, self.outbox = MemoryProfiles(), MemoryOutbox()
        self.app = Orchestrator(replace(FAKE_AGENTS, experience=experience_agent(self.profiles),
                                        fit=reassessment_agent(self.profiles, EXAMPLE_TERMS)),
                                self.outbox, memory_checkpointer())

    def handle(self, event_id, added=()):
        return self.app.handle(Event(
            event_id=event_id, session_id="s", user_id=USER, posting_id="edu-ai-service", posting_version=1,
            type=EventType.EVIDENCE_ADDED if added else EventType.POSTING_RECEIVED, evidence_ids=list(added),
            evidence_hash=hash_evidence(self.profiles.get("s", USER).evidence),
            received_at=datetime(2026, 12, 14, tzinfo=timezone.utc)))

    def register(self, sha):
        items = self.github.evidence(parse_link("https://github.com/team/app"), [sha * 40])
        self.profiles.add_evidence("s", USER, items)
        return [e.evidence_id for e in items]

    def test_team_only_hold_then_own_commit_action_then_repeat_silent(self):
        found = authors(self.github.commits(parse_link("https://github.com/team/app")))
        mine = next(a.author_id for a in found if a.label == "나")
        self.profiles.put("s", USER, Profile(confirmed_author_ids=[mine]))

        self.register("a")  # 팀원 커밋만 등록
        self.assertEqual(self.handle("posting").decision, Decision.HOLD)
        added = self.register("b")
        action = self.handle("mine", added)
        self.assertEqual(action.decision, Decision.ACTION)
        quotes = [(c.source_id, c.location, c.quote) for c in action.citations if c.source_type == SourceType.EVIDENCE]
        self.assertEqual(quotes, [(added[0], "chunk.py:2", "    # 관련 모델·모델군 제목 기준 청킹")])
        # 인용한 줄이 커밋의 그 위치에 원문 그대로 있다 (패치 새 파일의 2번째 줄)
        self.assertEqual(self.mine["files"][0]["patch"].splitlines()[2], "+" + quotes[0][2])

        repeat = self.handle("again", self.register("b"))
        self.assertEqual((repeat.decision, repeat.pack_id), (Decision.SILENT, None))
        self.assertEqual(self.outbox.list("s"), [])
