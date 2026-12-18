"""공고 정정 평가(#115)의 정정 공고 만들기와 지표 계산. 모델을 부르지 않는다."""
import unittest
from unittest import mock

from evals.experiments.correction_eval import SUFFIX, judge, numbers, score, versions


def row(rid, *, changed=False, v1="unverified", v2="unverified", cited=(), should_not_find=False, numbers=()):
    return {"requirement_id": rid, "changed": changed, "v1": v1, "v2": v2, "cited": list(cited),
            "should_not_find": should_not_find, "note": "", "unsupported_numbers": list(numbers)}


def result(mode, rows, **values):
    base = {"user": "U01", "job": "AI", "mode": mode, "asked_requirements": 1, "requirements": len(rows),
            "v2_calls": 1, "v2_input_tokens": 10, "v2_output_tokens": 2, "v2_cost": 0.001, "rows": rows}
    return base | values


class CorrectionEvalTest(unittest.TestCase):
    def test_versions_edit_one_required_requirement(self):
        from evals.datasets import retrieval_v2 as data

        posting = data.postings()[0]
        v1, v2, changed = versions(posting)
        self.assertEqual((v1.version, v2.version), (1, 2))
        diff = [(a.requirement_id, b.text) for a, b in zip(v1.requirements, v2.requirements) if a != b]
        self.assertEqual([key for key, _ in diff], [changed])
        self.assertTrue(diff[0][1].endswith(SUFFIX))
        self.assertEqual(next(r for r in v2.requirements if r.requirement_id == changed).level.value, "required")
        self.assertTrue(all(r.text in v2.raw_text for r in v2.requirements))

    def test_score_counts_false_changes_and_unsupported_judgments(self):
        rows = [row("a", v1="confirmed", v2="unverified"),  # 바뀌지 않았는데 상태가 바뀜
                row("b", changed=True, v1="unverified", v2="self_reported", cited=["e"]),  # 바뀐 요건은 오탐이 아니다
                row("c", v1="self_reported", v2="self_reported", should_not_find=True, cited=["e"]),  # 근거 없는 확인
                row("d", v1="partial", v2="partial"),  # 인용 없는 확인
                row("e", numbers=["30%"])]
        s = score([result("all", rows, asked_requirements=5), result("changed", [row("a")])])
        self.assertEqual((s["all"]["false_changes"], s["all"]["unsupported_confirm"],
                          s["all"]["confirm_without_citation"], s["all"]["unsupported_numbers"]), (1, 1, 1, 1))
        self.assertEqual((s["all"]["asked_requirements"], s["changed"]["asked_requirements"]), (5, 1))
        self.assertEqual(s["changed"]["false_changes"], 0)

    def test_failed_pairs_are_left_out(self):
        s = score([{"user": "U01", "mode": "changed", "error": "x"}])
        self.assertEqual(s["changed"]["pairs"], 0)

    def test_numbers_ignore_single_digits(self):
        self.assertEqual(numbers("3개 중 12건, 30% 증가"), {"12", "30%"})

    def test_repeated_user_keeps_first_failure_and_both_costs(self):
        first = result("changed", [row("a", v2="confirmed", should_not_find=True)])
        user = score([first, result("changed", [row("a")])])["changed"]["by_user"]["U01"]
        self.assertEqual((user["calls"], user["cost"], user["asked"], user["of"]), (2, 0.002, 2, 2))
        self.assertEqual((user["false_changes"], user["unsupported_confirm"]), (1, 1))

    def test_changed_mode_asks_only_the_edited_requirement(self):
        """실제 fit_agent를 쓰고 근거 탐색만 가짜로 바꾼다. 전(all)은 전체를, 후(changed)는 바뀐 요건만 묻는다."""
        from backend.app.agents.fit_search import Support
        from contracts import MatchStatus, RequirementMatch
        from evals.datasets import retrieval_v2 as data

        asked = []

        def find_support(requirements, evidence, llm=None, documents=()):
            asked.append(len(requirements))
            return [Support(RequirementMatch(requirement_id=r.requirement_id, status=MatchStatus.UNVERIFIED), [])
                    for r in requirements]

        user = data.users()[1]
        posting = next(p for p in data.postings() if data.relevance(user, p) == 2)
        with mock.patch("backend.app.agents.fit_search.find_support", find_support):
            judge(user, posting, data.relabels(), mode="all")
            judge(user, posting, data.relabels(), mode="changed")
        n = len(posting.requirements)
        self.assertEqual(asked, [n, n, n, 1])
