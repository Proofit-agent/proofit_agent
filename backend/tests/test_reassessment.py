from dataclasses import replace
from datetime import datetime, timezone
from unittest import TestCase

import httpx

from backend.app.agents.experience import experience_agent
from backend.app.agents.fake import FAKE_AGENTS, example_event
from backend.app.graph.orchestrator import Orchestrator, memory_checkpointer
from backend.app.agents.fit_search import Quote, Support
from backend.app.graph.reassessment import fit_agent, reassess, reassessment_agent
from backend.app.services.profiles import MemoryProfiles, Profile
from backend.app.tools.github import GitHub, authors, parse_link
from backend.tests.test_github import commit
from backend.tests.test_orchestrator import OrchestratorTest
from backend.app.services.outbox import MemoryOutbox
from contracts.event import Event, EventType
from contracts.response import ApprovalRequest, ApprovalStatus, Decision, MatchStatus, RequirementMatch, SourceType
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
                 changed_ids=None, preparation=None, event_id=None, find=None):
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
            find=find,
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

    def found(self, *quotes, status=MatchStatus.CONFIRMED, documented=()):
        """모델(find_support)이 preprocessing 요건에 대해 돌려준 것처럼 만든다."""
        match = RequirementMatch(requirement_id="preprocessing", status=status, note="모델 판단",
                                 evidence_ids=list(dict.fromkeys(e for e, _ in quotes)), documented_ids=list(documented))
        support = Support(match, [Quote(e, t) for e, t in quotes])
        self.seen = []

        def find(personal):
            self.seen.append([e.evidence_id for e in personal])
            return {"preprocessing": support}

        return find

    def test_model_quotes_are_cited_with_file_line(self):
        """#23: 모델이 고른 줄을 파일:줄 위치로 인용한다. 모델 판단과 정리 위치는 그대로 남긴다."""
        code_line = "# 문서를 주제 단위로 청킹하는 함수를 구현했습니다."
        commit = self.commit.model_copy(update={"excerpt": "feat: 새 문서 처리기\n" + code_line + "\n    return chunks",
                                                "location": "커밋 메시지, chunk.py:10,15"})
        find = self.found(("chunking", code_line), documented=["resume"])
        result = self.evaluate([commit, self.teammate, self.team_doc], newly_added=["chunking"], changed_ids=[],
                               find=find)
        self.assertEqual(self.seen, [["chunking"]])  # 팀원 커밋과 팀 문서는 모델에 넘기지 않는다
        self.assertEqual(result["decision"], Decision.ACTION)
        match = result["matches"][0]
        self.assertEqual((match.status, match.evidence_ids, match.documented_ids, match.note),
                         (MatchStatus.CONFIRMED, ["chunking"], ["resume"], "모델 판단"))
        self.assertEqual([(c.location, c.quote) for c in result["citations"] if c.source_type == SourceType.EVIDENCE],
                         [("chunk.py:10", code_line)])

    def test_model_quote_without_own_source_is_not_used(self):
        """원문 위치를 찾지 못한 줄이나 넘기지 않은 근거의 줄은 인용하지 않고 미확인이다."""
        find = self.found(("chunking", "지어낸 줄"), ("teammate", self.teammate.excerpt))
        result = self.evaluate([self.commit, self.teammate], changed_ids=["preprocessing"], find=find)
        self.assertEqual(result["decision"], Decision.HOLD)
        self.assertEqual((result["matches"][0].status, result["matches"][0].evidence_ids),
                         (MatchStatus.UNVERIFIED, []))
        self.assertEqual(result["citations"], [])

    def test_model_is_not_called_when_silent_early(self):
        find = self.found(("chunking", self.commit.excerpt))
        result = self.evaluate([self.commit], preferred=["백엔드 엔지니어"], find=find)
        self.assertEqual((result["decision"], self.seen), (Decision.SILENT, []))

    def test_s04_posting_without_requirements_asks_for_posting_text(self):
        """S04: 요건을 하나도 읽지 못한 공고는 커밋이 아니라 공고 원문을 다시 묻는다. 모델은 부르지 않는다."""
        find = self.found(("chunking", self.commit.excerpt))
        for version, changed_ids, ask in ((2, [self.requirement.requirement_id], "변경된 자격 요건"),
                                          (1, [], "자격 요건")):
            with self.subTest(version=version):
                self.posting = self.posting.model_copy(update={"requirements": [], "version": version})
                result = self.evaluate([self.commit], changed_ids=changed_ids, find=find)
                self.assertEqual((result["decision"], result["citations"]), (Decision.HOLD, []))
                self.assertTrue(result["ask_user"].startswith(ask))
                self.assertIn("공고 원문", result["ask_user"])
        self.assertEqual(self.seen, [])
        # 작업물을 추가해도 요건이 없으면 같은 질문이다
        result = self.evaluate([self.commit], newly_added=["chunking"], changed_ids=[])
        self.assertEqual(result["decision"], Decision.HOLD)
        self.assertIn("공고 원문", result["ask_user"])
        # 관심 직무가 아니면 묻지 않는다
        result = self.evaluate([self.commit], changed_ids=[], preferred=["백엔드 엔지니어"])
        self.assertEqual((result["decision"], result["ask_user"]), (Decision.SILENT, None))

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

    def test_s04_missing_posting_holds_with_answer_key_question(self):
        """S04: 요건이 이미지에만 있는 V2 누락본. 정답지 D7의 질문으로 HOLD, 제출 0건.
        근거가 그대로라 다시 찾지 않는다(#124). 정답지의 max_retries는 상한이다."""
        from backend.app.agents.fake import _load, posting_agent

        d7 = next(d for d in _load("expected/expected.json")["decisions"] if d["id"] == "D7")
        app = self.make(posting=lambda s: posting_agent(s, "-missing"))
        response = app.handle(example_event("v2-missing", "A", "learning-agent-junior", 2))
        self.assertEqual((response.decision.value, response.ask_user), (d7["action"], d7["ask_user"]))
        self.assertEqual(app.state("session-1", "A", "learning-agent-junior")["retry_count"], 0)
        self.assertEqual(self.outbox.list("session-1"), [])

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


class UnconfirmedAuthorTest(TestCase):
    """S09: 등록한 커밋은 있지만 본인 작성자를 고르지 않았으면, 커밋을 더 달라고 하지 않고 어느 작업이 본인 것인지 묻는다."""

    def handle(self, user, job, version):
        import json
        from backend.app.agents.fake import EXAMPLES, _user
        from backend.tests.test_fit_search import FakeModel

        items = {e["evidence_id"]: Evidence(**e) for e in json.loads(
            (EXAMPLES / "portfolios" / "evidence.json").read_text(encoding="utf-8"))["items"]}
        found = _user(user)
        profiles, outbox = MemoryProfiles(), MemoryOutbox()
        profiles.put("session-1", user, Profile(evidence=[items[i] for i in found["registered_evidence_ids"]],
                                                confirmed_author_ids=found["confirmed_author_ids"]))
        model = FakeModel(responses=[], seen=[])  # 본인 근거가 없으면 모델을 부르지 않는다
        app = Orchestrator(replace(FAKE_AGENTS, experience=experience_agent(profiles), fit=fit_agent(profiles, llm=model)),
                           outbox, memory_checkpointer())
        response = app.handle(example_event("e", user, job, version))
        self.assertEqual((model.seen, outbox.list("session-1")), ([], []))
        return response

    def test_s09_asks_which_work_is_yours(self):
        from backend.app.agents.fake import _load

        d4 = next(d for d in _load("expected/expected.json")["decisions"] if d["id"] == "D4")
        response = self.handle("C", "learning-agent-junior", 2)
        self.assertEqual((response.decision.value, response.ask_user), (d4["action"], d4["ask_user"]))
        self.assertEqual(response.citations, [])

    def test_team_document_only_keeps_asking_for_commits(self):
        """A-start는 팀 README만 있고 본인 작성자는 골랐다. 커밋이 없으니 본인 커밋을 달라고 한다(S08 첫 단계)."""
        response = self.handle("A-start", "edu-ai-service", 1)
        self.assertEqual(response.decision, Decision.HOLD)
        self.assertIn("커밋", response.ask_user)
        self.assertNotIn("어느 것", response.ask_user)

    def test_flag_needs_commits_without_chosen_author(self):
        from backend.app.graph.reassessment import unconfirmed_commits

        mine = Evidence(evidence_id="m", version="1", kind=EvidenceKind.COMMIT, author_id="me", title="t",
                        excerpt="x", location="a.py:1")
        team = mine.model_copy(update={"evidence_id": "t", "author_id": "mate"})
        doc = mine.model_copy(update={"evidence_id": "d", "kind": EvidenceKind.TEAM_DOC})
        self.assertTrue(unconfirmed_commits(Profile(evidence=[team, doc])))
        self.assertFalse(unconfirmed_commits(Profile(evidence=[team, mine], confirmed_author_ids=["me"])))
        self.assertFalse(unconfirmed_commits(Profile(evidence=[doc])))
        self.assertFalse(unconfirmed_commits(Profile()))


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


class FitAgentTest(TestCase):
    """S08: 실제 적합도 자리(fit_agent)를 총괄에 끼워 모델이 찾은 근거로 판단이 바뀐다. 모델은 가짜다."""

    def setUp(self):
        import json
        from backend.app.agents.fake import EXAMPLES

        items = {e["evidence_id"]: Evidence(**e) for e in json.loads(
            (EXAMPLES / "portfolios" / "evidence.json").read_text(encoding="utf-8"))["items"]}
        self.items, self.profiles = items, MemoryProfiles()
        self.doc = Evidence(evidence_id="resume-1", version="1", kind=EvidenceKind.PORTFOLIO, author_id="author-01",
                            title="제출용 포트폴리오", excerpt="설명서를 제목 기준으로 청킹했다", location="붙여넣은 문서")
        self.profiles.put("session-1", "A-start", Profile(evidence=[items["TEAM-README"], self.doc],
                                                          confirmed_author_ids=["author-01"]))

    def test_s08_model_found_commit_changes_hold_to_action(self):
        from backend.app.agents.fake import _posting
        from backend.tests.test_fit_search import APPROVE_ALL, FakeModel, full_answer, item

        line = "feat: 관련 모델·모델군 제목 기준 청킹과 적용 모델 태깅"
        model = FakeModel(responses=[full_answer(_posting("edu-ai-service", 1).requirements,
                                                 item("rag-pipeline", ("RAG-CHUNK", line), status="partial",
                                                      documented=[("resume-1", "설명서를 제목 기준으로 청킹했다")])),
                                     APPROVE_ALL],
                          seen=[])
        app = Orchestrator(replace(FAKE_AGENTS, experience=experience_agent(self.profiles),
                                   fit=fit_agent(self.profiles, llm=model)), MemoryOutbox(), memory_checkpointer())
        job = "edu-ai-service"
        self.assertEqual(app.handle(example_event("initial", "A-start", job, 1)).decision, Decision.HOLD)
        self.assertEqual(model.seen, [])  # 본인 근거가 없으면 모델을 부르지 않는다

        added = tuple(self.profiles.add_evidence("session-1", "A-start", [self.items["RAG-CHUNK"]]))
        event = example_event("added", "A-start", job, 1, added).model_copy(
            update={"evidence_hash": hash_evidence(self.profiles.get("session-1", "A-start").evidence)})
        action = app.handle(event)
        self.assertEqual(action.decision, Decision.ACTION)
        self.assertIn(("RAG-CHUNK", line), {(c.source_id, c.quote) for c in action.citations})
        match = next(m for m in app.state("session-1", "A-start", job)["matches"] if m.requirement_id == "rag-pipeline")
        self.assertEqual((match.status, match.evidence_ids, match.documented_ids),
                         (MatchStatus.PARTIAL, ["RAG-CHUNK"], ["resume-1"]))
        prompt = " ".join(str(m.content) for m in model.seen[0])
        self.assertNotIn("설명서를 제목 기준으로 청킹했다", prompt)  # 포트폴리오 문서는 도구로만 본다


class ChangedOnlyFitAgentTest(TestCase):
    """#115: 공고 정정에서는 바뀐 요건만 근거 탐색에 넘기고, 바뀌지 않은 요건은 마지막 판단을 그대로 둔다."""
    JOB = "learning-agent-junior"

    def setUp(self):
        from unittest import mock

        from backend.app.agents.fake import EVIDENCE_FOR, _evidence, _user
        from backend.app.graph import reassessment

        user = _user("A")
        self.items = _evidence()
        self.profiles = MemoryProfiles()
        self.profiles.put("session-1", "A", Profile(evidence=[self.items[i] for i in user["registered_evidence_ids"]],
                                                    confirmed_author_ids=user["confirmed_author_ids"]))
        self.asked, self.flip, self.runs = [], set(), 0

        def find_support(requirements, evidence, llm=None, documents=()):
            """EVIDENCE_FOR 표대로 찾는 가짜. flip에 든 요건은 두 번째 실행부터 근거를 놓친다(모델 비결정성)."""
            self.runs += 1
            self.asked.append([r.requirement_id for r in requirements])
            mine = {e.evidence_id: e for e in evidence}
            found = []
            for r in requirements:
                keys = [k for k in EVIDENCE_FOR.get(r.requirement_id, []) if k in mine]
                if r.requirement_id in self.flip and self.runs > 1:
                    keys = []
                quotes = [Quote(k, mine[k].excerpt.splitlines()[0]) for k in keys]
                status = MatchStatus.CONFIRMED if keys else MatchStatus.UNVERIFIED
                found.append(Support(RequirementMatch(requirement_id=r.requirement_id, status=status,
                                                      evidence_ids=keys, note="가짜"), quotes))
            return found

        patcher = mock.patch.object(reassessment, "find_support", find_support)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = Orchestrator(replace(FAKE_AGENTS, experience=experience_agent(self.profiles),
                                        fit=fit_agent(self.profiles, llm=object(), classify=lambda r: set())),
                                MemoryOutbox(), memory_checkpointer())

    def handle(self, event_id, version):
        event = example_event(event_id, "A", self.JOB, version).model_copy(
            update={"evidence_hash": hash_evidence(self.profiles.get("session-1", "A").evidence)})
        return self.app.handle(event)

    def matches(self):
        return {m.requirement_id: m for m in self.app.state("session-1", "A", self.JOB)["matches"]}

    def test_correction_searches_only_changed_requirements(self):
        self.assertEqual(self.handle("v2", 2).decision, Decision.ACTION)
        before = self.matches()
        self.assertEqual(len(self.asked[0]), len(before))  # 처음 평가는 전체를 본다

        self.assertEqual(self.handle("v3", 3).decision, Decision.ACTION)
        self.assertEqual(self.asked[1], ["ops-monitoring"])  # V3에서 바뀐 요건 하나만 묻는다
        after = self.matches()
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(after["ops-monitoring"].status, MatchStatus.CONFIRMED)

    def test_unchanged_requirement_does_not_flip_between_runs(self):
        """같은 입력에서 모델이 흔들려도 바뀌지 않은 요건의 판단은 바뀌지 않는다(판단 변화 알림 오탐 방지)."""
        self.flip.add("llm-eval")
        self.handle("v2", 2)
        self.assertEqual(self.matches()["llm-eval"].status, MatchStatus.CONFIRMED)
        self.handle("v3", 3)
        self.assertEqual(self.matches()["llm-eval"].status, MatchStatus.CONFIRMED)

    def test_new_evidence_since_last_evaluation_rechecks_every_requirement(self):
        self.handle("v2", 2)
        extra = self.items["RAG-HOLD"]
        self.profiles.add_evidence("session-1", "A", [extra.model_copy(update={"version": "new"})])
        self.handle("v3", 3)
        self.assertEqual(len(self.asked[1]), len(self.matches()))

    def test_same_matches_after_search_refresh_basis(self):
        self.handle("v2", 2)
        before = self.matches()
        extra = self.items["RAG-HOLD"].model_copy(update={"version": "new"})
        self.profiles.add_evidence("session-1", "A", [extra])
        event = example_event("extra", "A", self.JOB, 2).model_copy(update={
            "type": EventType.EVIDENCE_ADDED, "evidence_ids": [extra.evidence_id],
            "evidence_hash": hash_evidence(self.profiles.get("session-1", "A").evidence)})
        self.app.handle(event)
        self.assertEqual(before, self.matches())
        self.handle("v3", 3)
        self.assertEqual(self.asked[-1], ["ops-monitoring"])

    def test_newly_confirmed_author_rechecks_unchanged_requirement(self):
        profile = self.profiles.get("session-1", "A")
        self.profiles.put("session-1", "A", profile.model_copy(update={"confirmed_author_ids": []}))
        self.handle("v2", 2)
        self.assertEqual(self.matches()["llm-eval"].status, MatchStatus.UNVERIFIED)
        self.profiles.put("session-1", "A", profile)
        self.handle("v3", 3)
        self.assertIn("llm-eval", self.asked[-1])
        self.assertEqual(self.matches()["llm-eval"].status, MatchStatus.CONFIRMED)

    def test_cited_evidence_no_longer_own_is_rechecked(self):
        """작성자 선택을 바꿔 인용 근거가 본인 근거가 아니게 되면 그 요건은 그대로 두지 않는다."""
        self.handle("v2", 2)
        profile = self.profiles.get("session-1", "A")
        self.profiles.put("session-1", "A", profile.model_copy(update={"confirmed_author_ids": []}))
        self.handle("v3", 3)
        self.assertIn("llm-eval", self.asked[1])  # V3의 첫 시도. 뒤의 HOLD 재시도는 방금 다시 본 판단을 쓴다
        self.assertEqual(self.matches()["llm-eval"].status, MatchStatus.UNVERIFIED)

    def test_evidence_added_before_silent_version_is_not_hidden(self):
        """#115 리뷰: 근거를 추가한 뒤 요건이 그대로인 버전이 와서 SILENT로 끝나도(이전 matches를 둔다),
        다음 정정에서 바뀌지 않은 요건을 그 이전 matches로 두지 않고 새 근거로 다시 본다."""
        from backend.app.agents.fake import _user

        user = _user("A")
        profile = self.profiles.get("session-1", "A")
        held_back = [e for e in profile.evidence if e.evidence_id in ("RAG-CALC", "RAG-DEVSET")]
        self.profiles.put("session-1", "A", profile.model_copy(update={
            "evidence": [e for e in profile.evidence if e not in held_back]}))
        self.handle("v2", 2)
        self.assertEqual(self.matches()["llm-eval"].status, MatchStatus.UNVERIFIED)

        self.profiles.add_evidence("session-1", "A", held_back, user["confirmed_author_ids"])
        again = example_event("v2-again", "A", self.JOB, 2).model_copy(update={
            "event_id": "v2-again", "evidence_hash": hash_evidence(self.profiles.get("session-1", "A").evidence)})
        state = self.app.state("session-1", "A", self.JOB)
        self.assertNotEqual(state["done_evidence_hash"], again.evidence_hash)
        self.app.handle(again)  # 같은 V2 원문, 새 사건 ID: 요건이 그대로라 SILENT로 끝나고 matches는 그대로다
        state = self.app.state("session-1", "A", self.JOB)
        self.assertEqual(state["done_evidence_hash"], again.evidence_hash)
        self.assertEqual(self.matches()["llm-eval"].status, MatchStatus.UNVERIFIED)

        self.handle("v3", 3)
        self.assertIn("llm-eval", self.asked[-1])
        self.assertEqual(self.matches()["llm-eval"].status, MatchStatus.CONFIRMED)

    def test_kept_matches_are_ignored_for_events_that_must_recheck(self):
        """reassess는 작업물 사건·바뀐 요건·목록 없는 사건에 넘어온 kept_matches를 쓰지 않는다."""
        requirement = Requirement(requirement_id="r", text="RAG 자료를 전처리합니다.", level=RequirementLevel.REQUIRED)
        posting = Posting(posting_id="p", version=2, company="c", position="p", requirements=[requirement],
                          raw_text=requirement.text)
        stale = RequirementMatch(requirement_id="r", status=MatchStatus.CONFIRMED, evidence_ids=["x"], note="이전")
        for kind, changed in ((EventType.EVIDENCE_ADDED, []), (EventType.POSTING_RECEIVED, ["r"]),
                              (EventType.POSTING_RECEIVED, None)):
            with self.subTest(kind=kind, changed=changed):
                event = Event(event_id="e", type=kind, session_id="s", user_id="u", posting_id="p", posting_version=2,
                              evidence_ids=["x"] if kind == EventType.EVIDENCE_ADDED else [], evidence_hash="h",
                              received_at=datetime(2026, 12, 14, tzinfo=timezone.utc))
                state = {"event": event, "posting": posting, "evidence": []}
                if changed is not None:
                    state["changed_requirement_ids"] = changed
                result = reassess(state, preferred_positions=[], verified_author_ids=[], requirement_terms={},
                                  kept_matches={"r": stale})
                self.assertEqual(result["matches"][0].status, MatchStatus.UNVERIFIED)


class DocumentOnlyFitAgentTest(TestCase):
    """S05: 실제 적합도 자리에서 문서만 갖추면 되는 요건은 연습 없이 준비 완료다. 모델은 가짜다."""

    def setUp(self):
        import json
        from backend.app.agents.fake import EXAMPLES, _user

        items = {e["evidence_id"]: Evidence(**e) for e in json.loads(
            (EXAMPLES / "portfolios" / "evidence.json").read_text(encoding="utf-8"))["items"]}
        self.user = _user("A-docs")
        self.items = [items[i] for i in self.user["registered_evidence_ids"]]
        self.asked = []

    def classify(self, requirements):
        self.asked.append(sorted(r.requirement_id for r in requirements))
        return {"project-docs"}

    def handle(self, practice_done):
        return self.app(practice_done).handle(example_event("v2", "A-docs", "learning-agent-junior", 2))

    def app(self, practice_done, posting=FAKE_AGENTS.posting):
        from backend.app.agents.fake import _posting
        from backend.tests.test_fit_search import APPROVE_ALL, FakeModel, full_answer, item

        profiles = MemoryProfiles()
        profiles.put("session-1", "A-docs", Profile(
            evidence=self.items, confirmed_author_ids=self.user["confirmed_author_ids"],
            preparation=Preparation(practice_done=practice_done, document_done=self.user["document_done"])))
        line = next(i for i in self.items if i.evidence_id == "RAG-CALC").excerpt.splitlines()[0]
        model = FakeModel(responses=[full_answer(_posting("learning-agent-junior", 2).requirements,
                                                 item("llm-eval", ("RAG-CALC", line), status="partial")), APPROVE_ALL],
                          seen=[])
        # 테스트가 self.classify를 중간에 바꿀 수 있게 부를 때마다 읽는다
        return Orchestrator(replace(FAKE_AGENTS, posting=posting, experience=experience_agent(profiles),
                                    fit=fit_agent(profiles, llm=model, classify=lambda r: self.classify(r))),
                            MemoryOutbox(), memory_checkpointer())

    def broken(self, requirements):
        from backend.app.agents.fit_search import FitSearchError
        self.asked.append(sorted(r.requirement_id for r in requirements))
        raise FitSearchError("분류 실패")

    def test_unchanged_requirements_stay_silent_without_classifying(self):
        """#97 리뷰: 요건이 그대로인 공고는 분류기를 부르지 않고 SILENT다. 분류기가 실패하는 상태여도 같다."""
        app = self.app([])
        self.assertEqual(app.handle(example_event("v2", "A-docs", "learning-agent-junior", 2)).decision,
                         Decision.ACTION)
        self.asked.clear()
        self.classify = self.broken
        again = app.handle(example_event("v2-again", "A-docs", "learning-agent-junior", 2))
        self.assertEqual(again.decision, Decision.SILENT)
        self.assertEqual(self.asked, [])

    def test_closed_posting_stays_silent_without_classifying(self):
        """#97 리뷰: 마감된 공고는 분류기를 부르지 않고 SILENT다. 분류기가 실패하는 상태여도 같다."""
        def closed(state):
            update = FAKE_AGENTS.posting(state)
            return {**update, "posting": update["posting"].model_copy(
                update={"deadline": datetime(2020, 1, 1, tzinfo=timezone.utc)})}
        self.classify = self.broken
        response = self.app([], posting=closed).handle(example_event("v2", "A-docs", "learning-agent-junior", 2))
        self.assertEqual(response.decision, Decision.SILENT)
        self.assertEqual(self.asked, [])

    def test_practice_done_turns_action_into_silent(self):
        before = self.handle([])
        self.assertEqual(before.decision, Decision.ACTION)
        self.assertIsNone(before.approval_status)  # 문서는 끝났으니 질문만 낸다
        self.assertEqual(self.asked, [["llm-eval", "project-docs"]])

        self.asked.clear()
        self.assertEqual(self.handle(["llm-eval"]).decision, Decision.SILENT)
        self.assertEqual(self.asked, [["project-docs"]])

    def test_without_classifier_answer_document_requirement_stays_pending(self):
        self.classify = lambda requirements: set()
        self.assertEqual(self.handle(["llm-eval"]).decision, Decision.HOLD)


class ActionCitesJudgedRequirementTest(TestCase):
    """#100: 적합도가 ACTION을 내면 이번에 다시 판단한 요건을 공고 인용으로 남긴다.

    지원 전략(strategy._plan)은 같은 공고·버전의 공고 인용(location=요건 ID)에 해당하는 요건만 문장·질문 대상으로 잡는다.
    그래서 ACTION마다 그런 요건이 하나 이상 있고, 그 요건에 인용된 본인 근거가 붙어 있어야 한다.
    인용된 본인 근거는 모두 그런 요건 중 하나에 붙어 있어야 한다. 아니면 대비 팩이 근거를 쓰지 못한다.
    """

    CASES = [  # (사용자, 공고, 버전, 이번에 추가한 근거)
        ("A", "learning-agent-junior", 2, ()),
        ("A", "learning-agent-junior", 3, ()),
        ("A-docs", "learning-agent-junior", 2, ()),
        ("B", "learning-agent-junior", 3, ()),
        ("A", "edu-ai-service", 1, ()),
        ("A-start", "edu-ai-service", 1, ("RAG-CHUNK", "RAG-TABLE")),
        ("A-start", "learning-agent-junior", 3, ("RAG-LOG", "RAG-CALC")),
    ]
    USABLE = (MatchStatus.CONFIRMED, MatchStatus.PARTIAL, MatchStatus.SELF_REPORTED)

    @staticmethod
    def every_line(state):
        """모델이 근거마다 첫 줄을 모든 요건에 인용했다고 친다. 같은 근거가 여러 요건에 붙는 가장 나쁜 경우다."""
        def find(personal):
            quotes = [Quote(e.evidence_id, e.excerpt.splitlines()[0]) for e in personal]
            return {r.requirement_id: Support(
                match=RequirementMatch(requirement_id=r.requirement_id, status=MatchStatus.PARTIAL), quotes=quotes)
                for r in state["posting"].requirements}
        return find

    def evaluate(self, user, job, version, added, model):
        state = {"event": example_event("e", user, job, version, added), "previous_posting": None}
        state |= FAKE_AGENTS.posting(state)
        state |= FAKE_AGENTS.experience(state)
        return state, reassess(state, preferred_positions=[], verified_author_ids=["author-01"],
                               requirement_terms=EXAMPLE_TERMS, find=self.every_line(state) if model else None)

    def test_every_action_names_a_judged_requirement_with_cited_evidence(self):
        actions = 0
        for case in self.CASES:
            for model in (False, True):
                with self.subTest(case=case, model=model):
                    state, result = self.evaluate(*case, model)
                    if result["decision"] != Decision.ACTION:
                        continue
                    actions += 1
                    posting = state["posting"]
                    judged = {c.location for c in result["citations"] if c.source_type == SourceType.POSTING
                              and c.source_id == posting.posting_id and c.source_version == str(posting.version)}
                    self.assertTrue(judged)
                    self.assertLessEqual(judged, {r.requirement_id for r in posting.requirements})
                    cited = {c.source_id for c in result["citations"] if c.source_type == SourceType.EVIDENCE}
                    carried = {i for m in result["matches"] if m.requirement_id in judged and m.status in self.USABLE
                               for i in m.evidence_ids}
                    self.assertTrue(cited)
                    self.assertLessEqual(cited, carried)
        self.assertGreaterEqual(actions, 8)  # 검사가 비어 있지 않게: 두 방식 모두에서 ACTION이 여러 번 나온다
