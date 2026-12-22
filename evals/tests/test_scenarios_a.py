"""시나리오 실행과 판정을 모델 없이 검사한다."""
from unittest import TestCase
from unittest.mock import patch

from backend.app.agents.fake import FAKE_AGENTS
from evals.experiments.scenarios_a import (ASK_PURPOSE, SCENARIOS, Runner, _load, asks_for, check_step, expectations,
                                           judge, markdown, run_scenario)

TEXT = {"RAG-CALC": "test: 계산 검증\n    assert total == 3", "TEAM-VECTOR": "feat: 벡터 DB"}


def step(decision, citations=(), sentence_ids=(), **extra):
    return {"name": "단계", "decision": decision, "sentence_ids": list(sentence_ids), "retry_count": 0,
            "approval": None, "citations": [{"source_type": t, "source_id": i, "location": "x", "quote": q}
                                            for t, i, q in citations], **extra}


class CheckStepTest(TestCase):
    def test_pass_when_action_and_citations_match(self):
        s = step("ACTION", [("posting", "job", "필수"), ("evidence", "RAG-CALC", "    assert total == 3")])
        self.assertEqual(check_step(s, {"action": "ACTION", "must_cite": ["RAG-CALC"], "must_not_claim": []}, TEXT), [])

    def test_reports_wrong_action_missing_and_forbidden(self):
        s = step("ACTION", [("evidence", "TEAM-VECTOR", "feat: 벡터 DB")], sentence_ids=["TEAM-VECTOR"])
        problems = check_step(s, {"action": "HOLD", "must_cite": ["RAG-CALC"], "must_not_claim": ["TEAM-VECTOR"]},
                              TEXT)
        self.assertEqual(len(problems), 3)

    def test_quote_must_exist_in_source(self):
        s = step("ACTION", [("evidence", "RAG-CALC", "지어낸 줄")])
        self.assertIn("원문에 없는 인용", check_step(s, {"action": "ACTION"}, TEXT)[0])


class JudgeTest(TestCase):
    def setUp(self):
        self.expected = _load("expected/expected.json")

    def test_expectations_follow_answer_key(self):
        e = expectations(self.expected)
        self.assertEqual([x["action"] for x in e["S08"]], ["HOLD", "ACTION", "SILENT"])
        self.assertEqual([x["action"] for x in e["S05"]], ["ACTION", "SILENT"])
        self.assertEqual(e["S09"][0]["action"], "HOLD")

    def test_s04_allows_at_most_two_retries_and_no_submission(self):
        """근거가 그대로면 다시 찾지 않으므로(#124) 재검색 횟수는 상한만 본다."""
        for retries, problems in ((0, 1), (2, 1), (3, 2)):
            result = {"steps": [step("HOLD", retry_count=retries, ask_user="공고 원문을 붙여넣어 주세요.")],
                      "outbox_count": 1}
            self.assertEqual(len(judge("S04", result, self.expected, TEXT)), problems, retries)

    def test_s05_must_not_ask_approval_when_documents_done(self):
        result = {"steps": [step("ACTION", [("evidence", "RAG-CALC", "    assert total == 3")], approval="pending",
                                 questions=["어떻게 검증했나요?"]),
                            step("SILENT")], "outbox_count": 0}
        self.assertEqual(judge("S05", result, self.expected, TEXT), ["단계: 승인이 필요 없는 단계에서 문장 승인을 요청함"])

    def test_s05_shows_questions_only(self):
        """#91 리뷰: D2는 면접 질문만 보여 준다. 질문이 없거나 수정 문장을 내면 실패다."""
        calc = [("evidence", "RAG-CALC", "    assert total == 3")]
        passing = {"steps": [step("ACTION", calc, questions=["어떻게 검증했나요?"]), step("SILENT")], "outbox_count": 0}
        self.assertEqual(judge("S05", passing, self.expected, TEXT), [])
        empty = {"steps": [step("ACTION", calc, questions=[]), step("SILENT")], "outbox_count": 0}
        self.assertEqual(judge("S05", empty, self.expected, TEXT), ["단계: 예상 질문이 없음"])
        sentence = {"steps": [step("ACTION", calc, questions=["어떻게 검증했나요?"], sentence="검증했습니다.",
                                   sentence_ids=["RAG-CALC"]), step("SILENT")], "outbox_count": 0}
        self.assertEqual(judge("S05", sentence, self.expected, TEXT), ["단계: 승인이 필요 없는 단계에서 수정 문장을 제시함"])

    def s08(self, **d9):
        chunk = ("evidence", "RAG-CHUNK", "feat: 청킹")
        table = ("evidence", "RAG-TABLE", "feat: 표 복원")
        action = {"sentence": "청킹을 구현했습니다.", "sentence_ids": ["RAG-CHUNK", "RAG-TABLE"],
                  "questions": ["어떻게 나눴나요?"], "approval": "pending", **d9}
        return {"steps": [step("HOLD", ask_user="청킹에서 직접 만든 부분의 커밋이 있나요?"),
                          step("ACTION", [chunk, table], **action), step("SILENT")], "outbox_count": 0}

    def test_s08_passes_with_sentence_and_pending_approval(self):
        text = {**TEXT, "RAG-CHUNK": "feat: 청킹", "RAG-TABLE": "feat: 표 복원"}
        self.assertEqual(judge("S08", self.s08(), self.expected, text), [])

    def test_s08_fails_without_sentence_or_approval(self):
        """#91 리뷰: 저장된 ACTION 결과에서 문장·질문·승인만 비우면 실패해야 한다."""
        text = {**TEXT, "RAG-CHUNK": "feat: 청킹", "RAG-TABLE": "feat: 표 복원"}
        problems = judge("S08", self.s08(sentence=None, sentence_ids=[], questions=[], approval=None),
                         self.expected, text)
        self.assertEqual(problems, ["단계: 승인받을 대비 문장이 없음", "단계: 예상 질문이 없음",
                                    "단계: 문장 승인 None (기대 pending)"])

    def test_s09_fails_without_author_question(self):
        """#91 리뷰: HOLD여도 본인 작업을 묻지 않거나 다른 것을 물으면 실패다."""
        for ask in (None, "공고의 필수 요건과 직접 구현한 범위를 확인할 수 있는 커밋을 연결해 주세요.",
                    "직접 구현을 확인할 수 있는 커밋은 어떤 건가요?",  # 증빙 커밋 요청은 본인 몫 식별이 아니다
                    "직접 담당한 부분을 확인할 수 있도록 어떤 커밋이나 PR을 추가로 연결해 주실 수 있나요?",
                    "본인이 직접 담당한 부분은 어느 것인지 커밋을 새로 등록해 주세요.",
                    "직접 작성한 부분이 어느 것인지 확인할 수 있는 파일을 첨부해 주시겠어요?"):
            result = {"steps": [step("HOLD", ask_user=ask)], "outbox_count": 0}
            self.assertEqual(judge("S09", result, self.expected, TEXT),
                             ["단계: 질문이 목적과 다름 (기대: 작업 중 본인이 한 것을 고르게 묻기)"])

    def test_answer_key_questions_meet_their_purpose(self):
        """목적 낱말 묶음이 정답지 문구 자체를 통과시키는지 확인한다. 다른 말로 물어도 되지만 정답지는 통과해야 한다."""
        asks = {d["id"]: d["ask_user"] for d in self.expected["decisions"] if d.get("ask_user")}
        self.assertEqual(set(asks), set(ASK_PURPOSE))
        for key, question in asks.items():
            self.assertTrue(asks_for(question, *ASK_PURPOSE[key][1:]), key)

    def test_s09_passes_when_asking_which_existing_work_is_theirs(self):
        """기존 작업·작성자 중 본인을 가리키게 묻는 질문은 문구가 달라도 통과한다."""
        for ask in ("작업 목록에서 직접 하신 부분은 어느 것인가요?",
                    "보이는 작성자 중 본인 계정은 어느 것인가요?",
                    "팀 작업 중 직접 담당하신 부분을 골라 주시겠어요?",
                    # 이미 있는 자료를 가리키는 말(등록된·연결된·올려 주신)은 새 자료 요청이 아니다
                    "등록된 커밋 중 본인이 직접 작성한 부분은 어느 것인가요?",
                    "연결된 저장소의 작성자 중 어느 계정이 본인인가요?",
                    "올려 주신 커밋 목록 중 본인이 작성한 것은 어느 것인가요?"):
            result = {"steps": [step("HOLD", ask_user=ask)], "outbox_count": 0}
            self.assertEqual(judge("S09", result, self.expected, TEXT), [], ask)


class RunTest(TestCase):
    """S02·S06·S07을 가짜 에이전트로 끝까지 돌린다. 총괄과 모의 지원함은 실제 코드다."""

    def setUp(self):
        self.expected = _load("expected/expected.json")
        self.text = {e["evidence_id"]: e["excerpt"] for e in _load("portfolios/evidence.json")["items"]}
        self.runner = Runner(FAKE_AGENTS)

    def judge(self, sid, result):
        return judge(sid, result, self.expected, self.text)

    def test_every_scenario_has_expectations(self):
        self.assertEqual(set(expectations(self.expected)), set(SCENARIOS))

    def test_s02_resend_adds_nothing_and_keeps_approval(self):
        result = run_scenario("S02", self.runner)
        self.assertEqual([s["decision"] for s in result["steps"]], ["ACTION", "SILENT"])
        self.assertEqual(result["checks"],
                         {"new_notifications": 0, "new_packs": 0, "pending_approval_kept": True})
        self.assertEqual(self.runner.packs, 1)  # 첫 수신에서만 썼다
        self.assertEqual(self.judge("S02", result), [])

    def test_s02_reports_each_side_effect(self):
        result = run_scenario("S02", self.runner)
        result["checks"] = {"new_notifications": 1, "new_packs": 1, "pending_approval_kept": False}
        self.assertEqual(len(self.judge("S02", result)), 3)
        del result["checks"]  # 확인한 값이 없으면 통과로 보지 않는다
        self.assertEqual(len(self.judge("S02", result)), 3)

    def test_s06_two_clicks_leave_one_submission(self):
        result = run_scenario("S06", self.runner)
        self.assertEqual((result["checks"], result["outbox_count"]), ({"clicks": ["approved", "approved"]}, 1))
        self.assertEqual(self.judge("S06", result), [])
        self.assertEqual(self.judge("S06", {**result, "outbox_count": 2}), ["모의 지원함 2건 (기대 1)"])

    def test_s06_fails_without_a_sentence_to_approve(self):
        with patch.object(Runner, "click", return_value=None):
            result = run_scenario("S06", self.runner)
        self.assertEqual(len(self.judge("S06", result)), 2)  # 지원함 0건, 누른 결과 없음

    def test_s07_rejection_survives_reconnect(self):
        first = self.runner.app
        result = run_scenario("S07", self.runner)
        self.assertIsNot(self.runner.app, first)
        self.assertEqual((result["checks"], result["outbox_count"]), ({"approval": "rejected"}, 0))
        self.assertEqual(self.judge("S07", result), [])

    def test_s07_fails_when_rejection_is_not_recorded(self):
        with patch.object(Runner, "click"):
            result = run_scenario("S07", self.runner)
        self.assertEqual(self.judge("S07", result), ["다시 접속한 뒤 승인 상태 pending (기대 rejected)"])

    def test_report_shows_checked_values(self):
        r = {**run_scenario("S07", self.runner), "trace_id": "t", "seconds": 1, "problems": []}
        report = markdown({"date": "2026-12-21", "provider": "fake", "model": None, "langsmith_project": None,
                           "scenarios": {"S07": r}})
        self.assertIn("- 다시 접속한 뒤 승인 상태: rejected", report)
