"""총괄 흐름 테스트. 가짜 에이전트를 쓰므로 S01~S10을 실제로 통과했다는 뜻이 아니다."""
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from backend.app.agents.base import AgentFailure
from backend.app.agents.fake import EXAMPLES, FAKE_AGENTS, example_event, posting_agent
from backend.app.agents.strategy import StrategyError
from backend.app.graph.orchestrator import FAILED, RETRY_ASK, ApprovalError, Orchestrator, memory_checkpointer
from backend.app.services.outbox import MemoryOutbox
from contracts import ApprovalRequest, ApprovalStatus, Decision

JOB = "learning-agent-junior"
def fail(state):
    raise AgentFailure("모델이 쓸 수 있는 답을 주지 않음")


EXPECTED = json.loads((EXAMPLES / "expected" / "expected.json").read_text(encoding="utf-8"))["decisions"]


class OrchestratorTest(unittest.TestCase):
    def setUp(self):
        self.outbox, self.saver = MemoryOutbox(), memory_checkpointer()
        self.app = self.make()

    def make(self, **agents):
        return Orchestrator(replace(FAKE_AGENTS, **agents), self.outbox, self.saver)

    def state(self, user="A", job=JOB, session="session-1"):
        return self.app.state(session, user, job)

    def click(self, approval, approve=True, session="session-1", user="A", **changes):
        request = ApprovalRequest(approval_id=approval.approval_id, document_hash=approval.document_hash,
                                  approve=approve).model_copy(update=changes)
        return self.app.answer(session, user, JOB, request).status

    def sent(self):
        return len(self.outbox.list("session-1"))

    def test_decisions_match_answer_key(self):
        """D1~D9: 흐름을 거친 판단, 인용, 승인 여부가 정답지와 같다."""
        for d in EXPECTED:
            with self.subTest(d["id"]):
                self.setUp()
                if d["trigger"].startswith("등록: "):
                    self.app.handle(example_event("before", d["user_id"], "edu-ai-service", 1))
                    event = example_event("e", d["user_id"], "edu-ai-service", 1, tuple(d["must_cite"]))
                else:
                    name = d["trigger"].removesuffix(".md")
                    if name.endswith("-missing"):
                        self.app = self.make(posting=lambda s: posting_agent(s, "-missing"))
                    job, version = name.removesuffix("-missing").rsplit("-v", 1)
                    event = example_event("e", d["user_id"], job, int(version))
                r = self.app.handle(event)
                cited = {c.source_id for c in r.citations}
                self.assertEqual(r.decision.value, d["action"])
                self.assertLessEqual(set(d["must_cite"]), cited)
                self.assertFalse(cited & set(d["must_not_claim"]))
                self.assertEqual(r.approval_status == ApprovalStatus.PENDING, d["needs_approval"])
                self.assertEqual(self.sent(), 0)

    def test_duplicate_keeps_pending_approval(self):
        """S02: 같은 사건, 내용이 같은 새 사건 모두 추가 동작이 없고 승인은 그대로다."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        before = self.state()
        for event_id in ("e1", "e2"):
            self.assertEqual(self.app.handle(example_event(event_id, "A", JOB, 2)).decision, Decision.SILENT)
            self.assertEqual(self.state()["pack"], before["pack"])
            self.assertEqual(self.state()["approval"], before["approval"])
        self.assertEqual(self.click(before["approval"]), ApprovalStatus.APPROVED)
        self.assertEqual(self.sent(), 1)

    def test_new_version_invalidates_old_approval(self):
        """S03: 정정된 뒤 이전 승인을 눌러도 저장되지 않는다. 과거 버전이 늦게 와도 최신 팩이 남는다."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        old = self.state()["approval"]
        self.app.handle(example_event("e2", "A", JOB, 3))
        self.assertEqual(self.click(old), ApprovalStatus.INVALIDATED)
        self.assertEqual(self.app.handle(example_event("e3", "A", JOB, 2)).decision, Decision.SILENT)
        self.assertEqual(self.state()["pack"].posting_version, 3)
        self.assertEqual(self.state()["approval"].status, ApprovalStatus.PENDING)
        self.assertEqual(self.sent(), 0)

    def test_old_approval_is_invalid_even_if_new_version_holds(self):
        """S03: 새 버전에서 대비 팩을 만들지 못해도 이전 승인은 무효다."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        old = self.state()["approval"]
        self.app = self.make(experience=lambda s: {**FAKE_AGENTS.experience(s), "evidence": []})
        self.assertEqual(self.app.handle(example_event("e2", "A", JOB, 3)).decision, Decision.HOLD)
        self.assertEqual(self.click(old), ApprovalStatus.INVALIDATED)
        self.assertEqual(self.sent(), 0)

    def test_new_version_with_added_evidence_invalidates_old_approval(self):
        """S03: 작업물을 추가한 사건이 새 버전을 가져와도 이전 승인은 무효다."""
        def misses_change(state):
            return {**posting_agent(state), "changed_requirement_ids": []}

        for posting in (posting_agent, misses_change):
            with self.subTest(posting.__name__):
                self.setUp()
                self.app = self.make(posting=posting)
                self.app.handle(example_event("e1", "A-start", JOB, 2, ("RAG-CALC",)))
                old = self.state("A-start")["approval"]
                self.assertEqual(old.status, ApprovalStatus.PENDING)
                self.app.handle(example_event("e2", "A-start", JOB, 3, ("RAG-CHUNK",)))
                self.assertEqual(self.click(old, user="A-start"), ApprovalStatus.INVALIDATED)
                self.assertEqual(self.sent(), 0)

    def test_same_evidence_with_new_version_is_not_duplicate(self):
        """S03: 작업물이 그대로여도 공고가 새 버전이면 이전 승인은 무효다."""
        self.app.handle(example_event("e1", "A", JOB, 2, ("RAG-CALC",)))
        old = self.state()["approval"]
        self.app.handle(example_event("e2", "A", JOB, 3, ("RAG-CALC",)))
        self.assertEqual(self.state()["posting"].version, 3)
        self.assertEqual(self.click(old), ApprovalStatus.INVALIDATED)
        self.assertEqual(self.sent(), 0)

    def test_same_evidence_with_old_version_is_duplicate(self):
        """S02: 같은 작업물이 과거 버전으로 늦게 와도 최신 승인은 그대로다."""
        self.app.handle(example_event("e1", "A", JOB, 3, ("RAG-CALC",)))
        before = self.state()
        self.assertEqual(self.app.handle(example_event("e2", "A", JOB, 2, ("RAG-CALC",))).decision, Decision.SILENT)
        self.assertEqual((self.state()["pack"], self.state()["approval"]), (before["pack"], before["approval"]))
        self.assertEqual(self.click(before["approval"]), ApprovalStatus.APPROVED)

    def test_withdrawn_evidence_invalidates_approval(self):
        """S09: 문장에 쓴 근거가 빠지거나 내용이 바뀌면 승인은 무효다. 다른 근거가 바뀌면 그대로다."""
        def edit(target, change):
            def agent(state):
                out = FAKE_AGENTS.experience(state)
                items = [change(e) if e.evidence_id == target else e for e in out["evidence"]]
                return {**out, "evidence": [e for e in items if e]}
            return agent

        def edited(e):
            return e.model_copy(update={"excerpt": "고친 내용"})

        for target, change, status in (("RAG-CALC", lambda e: None, ApprovalStatus.INVALIDATED),
                                       ("RAG-CALC", edited, ApprovalStatus.INVALIDATED),
                                       ("RAG-LOG", edited, ApprovalStatus.APPROVED)):
            with self.subTest(target=target, status=status):
                self.setUp()
                self.app.handle(example_event("e1", "A", JOB, 2))
                approval = self.state()["approval"]
                self.app = self.make(experience=edit(target, change))
                self.app.handle(example_event("e2", "A", JOB, 2))
                self.assertEqual(self.click(approval), status)
                self.assertEqual(self.sent(), int(status == ApprovalStatus.APPROVED))

    def test_correction_during_approval(self):
        """S03: 승인을 확인한 직후 정정 공고가 끼어들어도 보지 않은 문장은 저장되지 않는다."""
        for no_pack in (False, True):  # 새 버전이 새 승인을 만드는 경우와 HOLD로 끝나는 경우
            with self.subTest(no_pack=no_pack):
                self.setUp()
                self.app.handle(example_event("e1", "A", JOB, 2))
                old, graph = self.state()["approval"], self.app._graph
                other = self.make(experience=lambda s: {**FAKE_AGENTS.experience(s), "evidence": []}
                                  if no_pack else FAKE_AGENTS.experience(s))
                resume = graph.invoke

                def interrupted(value, config):
                    other.handle(example_event("e2", "A", JOB, 3))
                    return resume(value, config)

                graph.invoke = interrupted
                self.assertEqual(self.click(old), ApprovalStatus.INVALIDATED)
                self.assertEqual(self.sent(), 0)
                graph.invoke = resume
                if not no_pack:  # 새 문장은 사용자가 직접 승인하면 저장된다
                    self.assertEqual(self.click(self.state()["approval"]), ApprovalStatus.APPROVED)
                    self.assertEqual([s.posting_version for s in self.outbox.list("session-1")], [3])

    def test_closed_posting_is_not_sent(self):
        """승인을 기다리는 사이 마감되면 저장하지 않고 무효로 바꾼다. 거절은 거절로 남긴다."""
        deadline = datetime(2026, 12, 20, tzinfo=timezone.utc)

        def with_deadline(state):
            out = posting_agent(state)
            return {**out, "posting": out["posting"].model_copy(update={"deadline": deadline})}

        for seconds, approve, status in ((-1, True, ApprovalStatus.APPROVED), (0, True, ApprovalStatus.INVALIDATED),
                                         (1, True, ApprovalStatus.INVALIDATED), (1, False, ApprovalStatus.REJECTED)):
            with self.subTest(seconds=seconds, approve=approve):
                self.setUp()
                self.app = Orchestrator(replace(FAKE_AGENTS, posting=with_deadline), self.outbox, self.saver,
                                        now=lambda: deadline + timedelta(seconds=seconds))
                self.app.handle(example_event("e1", "A", JOB, 2))
                approval = self.state()["approval"]
                self.assertEqual([self.click(approval, approve), self.click(approval)], [status] * 2)
                self.assertEqual(self.sent(), int(status == ApprovalStatus.APPROVED))

    def hold_with(self, changes):
        """S04 누락본으로 HOLD를 만든다. changes[n]이 참이면 n번째로 근거를 읽을 때 근거가 바뀐다."""
        reads, fits = [], []

        def experience(state):
            out = FAKE_AGENTS.experience(state)
            reads.append(1)
            if edits := sum(changes[:len(reads)]):  # 바뀐 횟수만큼 덧붙여 바뀌지 않은 읽기는 직전과 같다
                first = out["evidence"][0]
                out["evidence"] = [first.model_copy(update={"excerpt": f"{first.excerpt} {edits}"}),
                                   *out["evidence"][1:]]
            return out

        self.app = self.make(posting=lambda s: posting_agent(s, "-missing"), experience=experience,
                             fit=lambda s: fits.append(1) or FAKE_AGENTS.fit(s))
        self.assertEqual(self.app.handle(example_event("e1", "A", JOB, 2)).decision, Decision.HOLD)
        return len(reads), len(fits), self.state()["retry_count"]

    def test_hold_does_not_search_again_with_same_evidence(self):
        """S04 (#124): 다시 읽은 근거가 같으면 같은 입력으로 다시 판단하지 않는다."""
        self.assertEqual(self.hold_with([False] * 3), (2, 1, 0))

    def test_hold_searches_again_only_while_evidence_changes(self):
        """S04: 근거가 바뀌면 다시 판단하고, 최대 2번까지만 다시 찾는다."""
        self.assertEqual(self.hold_with([False, True, False]), (3, 2, 1))
        self.setUp()
        self.assertEqual(self.hold_with([False, True, True]), (3, 3, 2))

    def test_hold_rejudges_when_author_or_preparation_changes_during_event(self):
        """실제 경험 단계에서 근거 해시는 그대로인데 결과가 바뀌는 두 경우(#125 리뷰): 판단 중에 본인 작성자를
        확정하거나 준비 기록이 바뀌면 다시 판단한다. 이 분기는 이 두 경우를 위한 것이다."""
        from backend.app.agents.experience import experience_agent
        from backend.app.agents.fake import _evidence, _user
        from backend.app.services.profiles import MemoryProfiles, Profile

        found, items = _user("A"), _evidence()
        authors = found["confirmed_author_ids"]
        for name, before, after in (
                ("author", {"confirmed_author_ids": []}, {"confirmed_author_ids": authors}),
                ("preparation", {"confirmed_author_ids": authors},
                 {"confirmed_author_ids": authors, "practice_done": ["llm-eval"]})):
            with self.subTest(name):
                self.setUp()
                profiles, fits = MemoryProfiles(), []

                def put(values):
                    profile = Profile(evidence=[items[i] for i in found["registered_evidence_ids"]],
                                      confirmed_author_ids=values["confirmed_author_ids"])
                    if "practice_done" in values:
                        profile.preparation = profile.preparation.model_copy(
                            update={"practice_done": values["practice_done"]})
                    profiles.put("session-1", "A", profile)

                def fit(state, after=after):
                    if not fits:
                        put(after)  # 첫 판단 중에 사용자가 다른 화면에서 바꿨다
                    fits.append(1)
                    return FAKE_AGENTS.fit(state)

                put(before)
                self.app = self.make(posting=lambda s: posting_agent(s, "-missing"),
                                     experience=experience_agent(profiles), fit=fit)
                self.assertEqual(self.app.handle(example_event("e1", "A", JOB, 2)).decision, Decision.HOLD)
                self.assertEqual((len(fits), self.state()["retry_count"]), (2, 1))

    def test_silent_when_prepared(self):
        """S05: 면접 연습까지 마치면 조용히 끝난다."""
        self.assertEqual(self.app.handle(example_event("e1", "A-docs", JOB, 2)).decision, Decision.ACTION)
        self.setUp()

        def practiced(state):
            out = FAKE_AGENTS.experience(state)
            done = [*out["preparation"].practice_done, "llm-eval"]
            return {**out, "preparation": out["preparation"].model_copy(update={"practice_done": done})}

        self.app = self.make(experience=practiced)
        self.assertEqual(self.app.handle(example_event("e1", "A-docs", JOB, 2)).decision, Decision.SILENT)

    def test_approve_twice_sends_once(self):
        """S06"""
        self.app.handle(example_event("e1", "A", JOB, 2))
        approval = self.state()["approval"]
        self.assertEqual([self.click(approval), self.click(approval)], [ApprovalStatus.APPROVED] * 2)
        self.assertEqual(self.sent(), 1)

    def test_reject_is_kept(self):
        """S07: 거절한 뒤 승인을 눌러도 거절 그대로다."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        approval = self.state()["approval"]
        self.assertEqual(self.click(approval, approve=False), ApprovalStatus.REJECTED)
        self.app = self.make()
        self.assertEqual(self.click(approval), ApprovalStatus.REJECTED)
        self.assertEqual(self.sent(), 0)

    def test_added_evidence(self):
        """S08: HOLD → ACTION → SILENT"""
        job, added = ("A-start", "edu-ai-service", 1), ("RAG-CHUNK", "RAG-TABLE")
        events = (example_event("e1", *job), example_event("e2", *job, added), example_event("e3", *job, added))
        self.assertEqual([self.app.handle(e).decision.value for e in events], ["HOLD", "ACTION", "SILENT"])

    def test_restart_and_other_session(self):
        """S10: 저장소만 남기고 새로 만들어도 이어지고, 다른 세션은 보거나 승인할 수 없다."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        approval = self.state()["approval"]
        self.app = self.make()
        self.assertIsNone(self.state(session="session-2"))
        with self.assertRaises(ApprovalError):
            self.click(approval, session="session-2")
        self.assertEqual(self.click(approval), ApprovalStatus.APPROVED)
        self.assertEqual(self.outbox.list("session-2"), [])

    def test_changed_sentence_is_refused(self):
        self.app.handle(example_event("e1", "A", JOB, 2))
        with self.assertRaises(ApprovalError):
            self.click(self.state()["approval"], document_hash="다른 문장")
        self.assertEqual(self.sent(), 0)

    def test_failed_event_can_be_sent_again(self):
        """에이전트가 실패한 사건은 처리한 것으로 남지 않는다."""
        def broken(state):
            raise RuntimeError("모델 오류")

        event = example_event("e1", "A", JOB, 2)
        self.app = self.make(fit=broken)
        with self.assertRaises(RuntimeError):
            self.app.handle(event)
        self.app = self.make()
        self.assertEqual(self.app.handle(event).decision, Decision.ACTION)

    def test_failed_event_keeps_earlier_approval(self):
        """새 사건이 실패해도 다시 보내면 기다리던 승인을 이어서 누를 수 있다."""
        def broken(state):
            raise RuntimeError("모델 오류")

        self.app.handle(example_event("e1", "A", JOB, 2))
        approval = self.state()["approval"]
        self.app = self.make(posting=broken)
        with self.assertRaises(RuntimeError):
            self.app.handle(example_event("e2", "A", JOB, 2))
        with self.assertRaises(ApprovalError):
            self.click(approval)
        self.app = self.make()
        self.app.handle(example_event("e2", "A", JOB, 2))
        self.assertEqual(self.click(approval), ApprovalStatus.APPROVED)

    def test_expected_agent_failure_is_a_hold(self):
        """#30: 대비 팩 작성 실패는 500이 아니라 HOLD와 이유로 알린다. 다시 보내면 이어서 처리한다."""
        def broken(state):
            raise StrategyError("2번 물어도 쓸 수 있는 답을 받지 못했다. 마지막 이유: 문장에 근거에 없는 수치")

        event = example_event("e1", "A", JOB, 2)
        self.app = self.make(strategy=broken)
        response = self.app.handle(event)
        self.assertEqual((response.decision, response.reason, response.ask_user),
                         (Decision.HOLD, FAILED["strategy"], RETRY_ASK))
        self.assertNotIn("수치", response.reason)  # 모델 답 같은 내부 내용은 화면에 보이지 않는다
        self.assertEqual((response.event_id, response.citations, response.pack_id), ("e1", [], None))
        self.app = self.make()
        self.assertEqual(self.app.handle(event).decision, Decision.ACTION)
        self.assertEqual(self.state()["done_event_ids"], ["e1"])

    def test_agent_failure_names_the_failed_step(self):
        for name in FAILED:
            with self.subTest(name):
                def broken(state):
                    raise AgentFailure("실패")

                self.app = Orchestrator(replace(FAKE_AGENTS, **{name: broken}), MemoryOutbox(), memory_checkpointer())
                self.assertEqual(self.app.handle(example_event("e1", "A", JOB, 2)).reason, FAILED[name])

    def test_expected_failure_keeps_earlier_approval(self):
        """#31 리뷰: 승인 대기 중 새 사건이 실패해도 다시 보내지 않고 바로 기다리던 승인을 누를 수 있다."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        before, approval = self.state(), self.state()["approval"]
        self.app = self.make(fit=fail)
        self.assertEqual(self.app.handle(example_event("e2", "A", JOB, 2)).decision, Decision.HOLD)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.click(approval), ApprovalStatus.APPROVED)

    def test_expected_failure_leaves_no_partial_state(self):
        """#31 리뷰: 공고 정리가 승인을 무효화한 뒤 대비 팩 작성이 실패하면, 새 공고와 무효화를 남기지 않는다."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        self.click(self.state()["approval"], approve=False)
        before = self.state()
        self.app = self.make(strategy=fail)
        self.assertEqual(self.app.handle(example_event("e2", "A", JOB, 3)).decision, Decision.HOLD)
        self.assertEqual(self.state(), before)
        self.app = self.make()
        self.assertEqual(self.app.handle(example_event("e2", "A", JOB, 3)).decision, Decision.ACTION)
        self.assertEqual(self.state()["posting"].version, 3)

    def test_expected_failure_keeps_invalidation(self):
        """#31 리뷰(S03): 승인 대기 중 공고 요건이 바뀌고 대비 팩 작성이 실패해도, 옛 문장의 승인은 무효로 남는다."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        approval = self.state()["approval"]
        self.app = self.make(strategy=fail)
        self.assertEqual(self.app.handle(example_event("e2", "A", JOB, 3)).decision, Decision.HOLD)
        self.assertEqual(self.state()["approval"].status, ApprovalStatus.INVALIDATED)
        self.assertEqual(self.state()["posting"].version, 2)  # 무효화 말고는 실행 전 그대로다
        self.assertEqual(self.click(approval), ApprovalStatus.INVALIDATED)
        self.assertEqual(self.sent(), 0)
        self.app = self.make()  # 다시 보내면 새 버전으로 새 문장을 만든다
        self.assertEqual(self.app.handle(example_event("e2", "A", JOB, 3)).decision, Decision.ACTION)
        self.assertEqual(self.state()["approval"].status, ApprovalStatus.PENDING)
        self.assertEqual(self.state()["pack"].posting_version, 3)

    def test_invalidation_is_kept_after_an_earlier_crash(self):
        """버그 예외로 멈춰 승인 interrupt가 없는 상태에서도 무효화를 남긴다(독립 리뷰에서 찾음)."""
        self.app.handle(example_event("e1", "A", JOB, 2))
        approval = self.state()["approval"]
        self.app = self.make(experience=lambda s: (_ for _ in ()).throw(RuntimeError("버그")))
        with self.assertRaises(RuntimeError):
            self.app.handle(example_event("e2", "A", JOB, 2))
        self.app = self.make(fit=fail)
        self.app.handle(example_event("e3", "A", JOB, 3))
        self.assertEqual(self.state()["approval"].status, ApprovalStatus.INVALIDATED)
        self.app = self.make()
        self.app.handle(example_event("e1", "A", JOB, 2))  # 중복 사건이 멈춘 단계를 끝내도
        self.assertEqual(self.click(approval), ApprovalStatus.INVALIDATED)
        self.assertEqual(self.sent(), 0)

    def test_unread_new_posting_invalidates_waiting_approval(self):
        """새 버전 공고를 읽지 못하면 요건이 바뀌었는지 모르므로 옛 문장의 승인을 막는다. 같은 버전이면 승인은 그대로다."""
        for version, expected in ((3, ApprovalStatus.INVALIDATED), (2, ApprovalStatus.APPROVED)):
            with self.subTest(version=version):
                self.saver, self.outbox = memory_checkpointer(), MemoryOutbox()
                self.app = self.make()
                self.app.handle(example_event("e1", "A", JOB, 2))
                approval = self.state()["approval"]
                self.app = self.make(posting=fail)
                self.app.handle(example_event("e2", "A", JOB, version))
                self.assertEqual(self.click(approval), expected)
                self.assertEqual(self.sent(), int(expected == ApprovalStatus.APPROVED))

    def test_expected_failure_on_first_event_leaves_nothing(self):
        self.app = self.make(posting=fail)
        self.app.handle(example_event("e1", "A", JOB, 2))
        self.assertIsNone(self.state())

    def test_agent_must_return_only_its_values(self):
        self.app = self.make(experience=lambda s: {"evidence": []})
        with self.assertRaises(ValueError):
            self.app.handle(example_event("e1", "A", JOB, 2))


if __name__ == "__main__":
    unittest.main()
