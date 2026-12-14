from datetime import datetime, timezone
from unittest import TestCase

from backend.app.graph.reassessment import reassess
from contracts.event import Event, EventType
from contracts.response import Decision, MatchStatus, SourceType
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
