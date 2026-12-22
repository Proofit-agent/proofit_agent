"""합성 검증 자료와 지표 계산을 모델 없이 확인한다. 여기서 나온 값은 모델의 성능이 아니다(#146)."""
import copy
import unittest

from backend.app.agents.contribution import Grade, Reviewed
from evals.experiments.da_v2 import EXAMPLES, ROOT, load
from evals.experiments.direct_work_eval import DATASET, cases, grade_rows, judge, labelled
from evals.experiments.fit_metrics import confusion, metrics, report

LEVELS = {"direct", "supporting", "contradicted", "others", "unrelated"}
STATUSES = {"confirmed", "partial", "self_reported", "unverified"}


def oracle(batch, pick=lambda want: want.split("|")[0]):
    """정답을 그대로 답하는 검토. pick으로 일부러 틀리게 만들 수 있다."""
    def review(asks, lines):
        reviewed = Reviewed(incomplete={n: batch[n]["missing"] for n in range(len(asks))})
        for n, line in enumerate(lines):
            case = batch[line.requirement]
            text = {e["id"]: e["excerpt"].splitlines() for e in case["evidence"]}
            gold = next((q["levels"] for q in labelled(case) if q["evidence"] == line.source.evidence_id
                         and text[q["evidence"]][q["line"]] == line.text), {})
            levels = {int(k): pick(v) for k, v in gold.items()}
            reviewed.grades[n] = Grade(*(frozenset(k for k, v in levels.items() if v == name)
                                         for name in ("direct", "supporting", "contradicted", "others")))
        review.lines, review.reviewed = lines, reviewed
        return reviewed
    return review


class DatasetTest(unittest.TestCase):
    def setUp(self):
        self.data = load(DATASET)
        self.cases = cases(self.data)

    def test_references_are_consistent(self):
        self.assertEqual(len({c["id"] for c in self.cases}), len(self.cases))
        self.assertEqual({p["id"] for p in self.data["postings"]}, {"backend", "frontend", "ai", "data", "devops", "qa"})
        for case in self.cases:
            with self.subTest(case["id"]):
                text = {e["id"]: e["excerpt"].splitlines() for e in case["evidence"]}
                self.assertTrue(case["expected"]["lines"] and case["tasks"])
                for q in labelled(case):
                    self.assertTrue(text[q["evidence"]][q["line"]].strip())
                    self.assertLessEqual({int(k) for k in q["levels"]}, set(range(len(case["tasks"]))))
                    self.assertLessEqual({v for level in q["levels"].values() for v in level.split("|")}, LEVELS)
                status = case["expected"]["status"]
                self.assertEqual(status is None, "unsettled" in case["expected"])
                self.assertLessEqual(set((status or "partial").split("|")), STATUSES)

    def test_every_field_has_both_sides_of_the_contrast(self):
        for posting in self.data["postings"]:
            built, helped = [{k: v["status"] for k, v in p["expected"].items()} for kind in ("built", "helped")
                             for p in self.data["profiles"] if p["id"] == f"{posting['id']}-{kind}"]
            self.assertEqual(set(built.values()), {"confirmed"})
            self.assertGreaterEqual(sum(v != "confirmed" for v in helped.values()), 3)

    def test_v2_requirements_are_not_reused(self):
        v2 = {r["text"] for rows in load(EXAMPLES / "jobs/requirements.json")["postings"].values() for r in rows}
        self.assertFalse(v2 & {c["text"] for c in self.cases})

    def test_right_review_gives_the_expected_status(self):
        """검토가 정답과 같으면 상태도 정답이어야 한다. 틀리면 자료나 상태를 정하는 코드가 잘못된 것이다."""
        for case in self.cases:
            with self.subTest(case["id"]):
                review = oracle([case])
                rows, _ = judge([case], review)
                if case["expected"]["status"]:
                    self.assertIn(rows[0]["final"], case["expected"]["status"].split("|"))
                self.assertTrue(all(g["right"] is not False for g in grade_rows([case], review.lines, review.reviewed)))

    def test_code_only_quotes_reach_the_first_line_rule(self):
        """코드 줄만 인용한 사례에서 첫 줄 규칙이 실제로 쓰이고, 첫 줄을 느슨하게 보면 과대 확인으로 잡힌다."""
        coded = [c for c in self.cases if c["id"].startswith("code-only-")]
        right = {c["id"] for c in coded if c["expected"]["status"] == "confirmed"}

        def confirmed(pick):
            return {r["id"] for r in judge(coded, oracle(coded, pick))[0] if r["final"] == "confirmed"}
        # 인용한 코드 줄은 모두 일부로 보고 첫 줄만 정답대로 본다. 첫 줄 규칙이 없으면 하나도 확인됨이 되지 않는다
        self.assertEqual(right, {"code-only-direct"})
        self.assertEqual(confirmed(lambda want: "supporting" if "supporting" in want else want.split("|")[0]), right)
        self.assertGreater(len(confirmed(lambda want: "direct") - right), 1)

    def test_careless_review_is_caught(self):
        """관련된 줄을 모두 직접 한 일로 보면 과대 확인으로 잡혀야 한다."""
        rows, _ = judge(self.cases, oracle(self.cases, pick=lambda want: "direct"))
        result = metrics({"rows": rows})
        self.assertGreaterEqual(int(result["과대 확인"].split()[0]), 20)
        self.assertEqual(result["confirmed 재현율"], "100.0%")


class MetricsTest(unittest.TestCase):
    def test_existing_records_keep_their_reported_numbers(self):
        for name, right, over, broken in (("before", 50, 10, 9), ("parts", 53, 14, 1)):
            result = metrics(load(ROOT / f"evals/results/da-v2-2026-12-22-{name}.json"))
            self.assertEqual((result["판정"], result["정답 일치"], result["모델이 맞혔는데 후처리에서 틀림"]), (88, right, broken))
            self.assertTrue(result["과대 확인"].startswith(f"{over} "))

    def test_failed_runs_stay_in_the_denominator(self):
        record = load(ROOT / "evals/results/da-v2-2026-12-22-before.json")
        failed = {**copy.deepcopy(record), "failed": [{"error": "FitSearchError", "calls": [{"cost": 0.5}]}]}
        result = metrics(failed)
        self.assertEqual((result["판정"], result["정답 일치"], result["실패한 실행"], result["비용(USD)"]), (99, 50, 1, 0.5))
        self.assertEqual(sum(n for (_, final), n in confusion(failed).items() if final == "없음"), 11)

    def test_quotes_are_checked_before_they_are_replaced(self):
        run = {"given": {"r": [["a", "[a] 원문  줄"], ["a", "지어낸 줄"], ["b", "원문 줄"]]}, "quotes": {"r": [["a", "원문 줄"]]}}
        result = metrics({"rows": [], "evidence": {"a": ["원문 줄"]}, "runs": [run]})
        self.assertEqual(result["모델이 쓴 인용 중 원문과 같은 것"], "1/3")

    def test_silent_reviewer_gets_no_credit_for_unlabelled_tasks(self):
        grades = [{"expected": "direct", "got": "unrelated", "right": False}, {"expected": None, "got": "unrelated", "right": None},
                  {"expected": None, "got": "direct", "right": None}]
        result = metrics({"rows": [], "grades": grades})
        self.assertEqual((result["줄별 직접 기여 판정"], result["정답에 없는 작업까지 직접으로 봄"]), ("0.0%", 1))

    def test_several_right_answers_and_unsettled_rows(self):
        rows = [{"id": "a", "expected": "partial|unverified", "final": "unverified"},
                {"id": "b", "expected": "partial|unverified", "final": "confirmed"},
                {"id": "c", "expected": None, "final": "confirmed"},
                {"id": "d", "expected": "confirmed", "proposed": "confirmed", "final": "partial"}]
        result = metrics({"rows": rows})
        self.assertEqual((result["판정"], result["정답 미정"], result["정답 일치"], result["confirmed 정밀도"],
                          result["confirmed 재현율"], result["모델이 맞혔는데 후처리에서 틀림"]), (3, 1, 1, "0.0%", "0.0%", 1))
        self.assertIn("partial 또는 unverified", report({"x": {"rows": rows}}))


if __name__ == "__main__":
    unittest.main()
