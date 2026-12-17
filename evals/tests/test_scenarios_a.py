"""A 담당 시나리오 판정을 모델 없이 검사한다."""
from unittest import TestCase

from evals.experiments.scenarios_a import _load, check_step, expectations, judge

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

    def test_s04_needs_two_retries_and_no_submission(self):
        result = {"steps": [step("HOLD", retry_count=1)], "outbox_count": 1}
        self.assertEqual(len(judge("S04", result, self.expected, TEXT)), 2)

    def test_s05_must_not_ask_approval_when_documents_done(self):
        result = {"steps": [step("ACTION", [("evidence", "RAG-CALC", "    assert total == 3")], approval="pending"),
                            step("SILENT")], "outbox_count": 0}
        self.assertEqual(judge("S05", result, self.expected, TEXT), ["문서 준비가 끝났는데 문장 승인을 요청함"])
