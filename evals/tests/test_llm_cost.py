"""LLM 비용 측정 스크립트(#106)의 오프라인 부분. API를 부르지 않는다."""
import unittest

from contracts import Requirement, RequirementLevel
from evals.experiments import llm_cost

REQ, PREF = RequirementLevel.REQUIRED, RequirementLevel.PREFERRED


class LlmCostTest(unittest.TestCase):
    def test_extraction_quality_compares_text_and_level(self):
        expected = [Requirement(requirement_id="a", text="Python  경험", level=REQ),
                    Requirement(requirement_id="b", text="SQL", level=REQ)]
        got = [Requirement(requirement_id="x", text="Python 경험", level=PREF),
               Requirement(requirement_id="y", text="Docker", level=REQ)]
        result = llm_cost.extraction_quality(expected, got)
        self.assertEqual((result["text_match"], result["level_match"]), (1, 0))
        self.assertEqual((result["recall"], result["precision"]), (0.5, 0.5))

    def test_workflow_reuse_cuts_repeated_extraction(self):
        result = llm_cost.workflow_compare()
        self.assertEqual(result["reuse_off"]["extraction_calls"], 3)
        self.assertEqual(result["reuse_on"]["extraction_calls"], 1)

    def test_estimate_is_labelled_and_needs_no_api(self):
        result = llm_cost.estimate(repeat=2, with_fit=False)
        self.assertEqual(result["kind"], "estimate")
        self.assertEqual(result["llm_calls"], 12)  # 공고 5건 + 대비 팩 1건, 두 번씩
        self.assertGreater(result["cost_usd_upper_bound"], result["cost_usd"])
