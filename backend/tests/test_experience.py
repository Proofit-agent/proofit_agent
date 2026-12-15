import json
import unittest
from dataclasses import replace

from backend.app.agents.experience import StaleEvidence, experience_agent
from backend.app.agents.fake import EXAMPLES, FAKE_AGENTS, example_event, posting_agent
from backend.app.graph.orchestrator import Orchestrator, memory_checkpointer
from backend.app.services.outbox import MemoryOutbox
from backend.app.services.profiles import MemoryProfiles, Profile
from contracts import Evidence, Preparation

EXPECTED = json.loads((EXAMPLES / "expected" / "expected.json").read_text(encoding="utf-8"))["decisions"]
ITEMS = {e["evidence_id"]: Evidence(**e) for e in
         json.loads((EXAMPLES / "portfolios" / "evidence.json").read_text(encoding="utf-8"))["items"]}
USERS = json.loads((EXAMPLES / "portfolios" / "users.json").read_text(encoding="utf-8"))["users"]
SESSION, JOB = "session-1", "learning-agent-junior"


class ExperienceTest(unittest.TestCase):
    def setUp(self):
        self.profiles = MemoryProfiles()
        for u in USERS:
            self.profiles.put(SESSION, u["user_id"], Profile(
                evidence=[ITEMS[i] for i in u["registered_evidence_ids"]], confirmed_author_ids=u["confirmed_author_ids"],
                preparation=Preparation(practice_done=u["practice_done"], document_done=u["document_done"])))
        self.agent = experience_agent(self.profiles)

    def app(self, **agents):
        return Orchestrator(replace(FAKE_AGENTS, experience=self.agent, **agents), MemoryOutbox(), memory_checkpointer())

    def test_decisions_match_answer_key(self):
        """실제 개인 경험 분석을 총괄에 끼워도 D1~D9가 정답지와 같다. 나머지 셋은 가짜다."""
        for d in EXPECTED:
            with self.subTest(d["id"]):
                self.setUp()
                app, user = self.app(), d["user_id"]
                if d["trigger"].startswith("등록: "):
                    app.handle(example_event("before", user, "edu-ai-service", 1))
                    added = self.profiles.add_evidence(SESSION, user, [ITEMS[i] for i in d["must_cite"]])
                    event = example_event("e", user, "edu-ai-service", 1, tuple(added))
                else:
                    name = d["trigger"].removesuffix(".md")
                    if name.endswith("-missing"):
                        app = self.app(posting=lambda s: posting_agent(s, "-missing"))
                    job, version = name.removesuffix("-missing").rsplit("-v", 1)
                    event = example_event("e", user, job, int(version))
                response = app.handle(event)
                cited = {c.source_id for c in response.citations}
                self.assertEqual(response.decision.value, d["action"])
                self.assertLessEqual(set(d["must_cite"]), cited)
                self.assertFalse(cited & set(d["must_not_claim"]))

    def test_only_confirmed_authors(self):
        """S09: 팀원 커밋과 팀 문서는 빠진다. 본인을 고르지 않았으면 아무것도 넘기지 않는다."""
        mine = self.agent({"event": example_event("e", "A", JOB, 2)})["evidence"]
        self.assertEqual({e.author_id for e in mine}, {"author-01"})
        self.assertEqual(len(mine), 12)
        self.assertEqual(self.agent({"event": example_event("e", "C", JOB, 2)})["evidence"], [])

    def test_portfolio_doc_is_not_evidence(self):
        """본인이 붙여넣은 정리 문서도 근거로 넘기지 않는다. 정리 문서만 바뀌면 사건의 해시도 그대로다."""
        doc = Evidence(evidence_id="notion-1", version="1", kind="portfolio", author_id="author-01",
                       title="노션 포트폴리오", excerpt="RAG 청킹을 맡았다", location="노션")
        before = example_event("e", "A", JOB, 2)
        self.profiles.add_evidence(SESSION, "A", [doc])
        state = self.agent({"event": before})  # 해시가 그대로라 오래된 사건으로 보지 않는다
        self.assertNotIn("notion-1", {e.evidence_id for e in state["evidence"]})
        self.assertEqual(len(state["evidence"]), 12)

    def test_stale_event_is_refused(self):
        """사건을 만든 뒤 근거가 바뀌었거나, 등록하지 않은 근거가 들어 있으면 멈춘다."""
        event = example_event("e", "A-start", JOB, 2)
        with self.assertRaises(StaleEvidence):
            self.agent({"event": event.model_copy(update={"evidence_ids": ["RAG-LOG"]})})
        self.profiles.add_evidence(SESSION, "A-start", [ITEMS["RAG-LOG"]])
        with self.assertRaises(StaleEvidence):
            self.agent({"event": event})

    def test_other_session_is_empty(self):
        self.assertEqual(self.profiles.get("session-2", "A"), Profile())
        self.profiles.get(SESSION, "A").evidence.clear()  # 꺼낸 값을 고쳐도 저장된 값은 그대로다
        self.assertEqual(len(self.profiles.get(SESSION, "A").evidence), 16)

    def test_add_evidence_returns_only_new(self):
        """S08: 같은 근거를 다시 넣으면 새로 추가된 것이 없다."""
        log = ITEMS["RAG-LOG"]
        self.assertEqual(self.profiles.add_evidence(SESSION, "A-start", [log, log]), ["RAG-LOG"])
        self.assertEqual(self.profiles.add_evidence(SESSION, "A-start", [log]), [])
        self.assertEqual(self.profiles.add_evidence(SESSION, "A-start", [log.model_copy(update={"version": "2"})]),
                         ["RAG-LOG"])
        self.assertEqual(len(self.profiles.get(SESSION, "A-start").evidence), 2)


if __name__ == "__main__":
    unittest.main()
