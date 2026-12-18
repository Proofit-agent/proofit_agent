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

    def test_summaries_group_by_task_and_name_lost_agents(self):
        base = {"node_name": "model", "run_id": "r", "model_name": "gpt-6-luna", "provider": "openai",
                "input_tokens": 100, "output_tokens": 10, "cached_input_tokens": 0, "cache_creation_tokens": 0,
                "cache_hit_ratio": 0.0, "estimated_cost": 0.001, "latency_ms": 5.0, "execution_status": "success",
                "llm_call_count": 1, "cost_basis": "x"}
        rows = [{**base, "case": "fit_search:A", "phase": "cold", "attempt": 0, "agent_name": "unknown",
                 "trace_id": f"t{n}", "run_id": f"r{n}"} for n in range(3)]
        rows.append({**base, "case": "fit_search:A", "phase": "cold", "attempt": 0,
                     "agent_name": "fit_search_review", "trace_id": "t9", "run_id": "r9"})
        result = llm_cost.summaries(rows)["summary"]
        self.assertEqual((result["request_count"], result["llm_call_count"]), (1, 4))
        self.assertEqual(set(result["by_agent"]), {"fit_search", "fit_search_review"})
