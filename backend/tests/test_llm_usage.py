"""LLM 호출 측정(#106). 실제 모델 없이 usage_metadata를 돌려주는 가짜 모델로 확인한다."""
import json
import logging
import os
import unittest
from typing import TypedDict
from unittest.mock import patch

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph

from backend.app.agents import posting_extract, strategy
from backend.app.agents.posting_extract import extract_requirements
from backend.app.llm.usage import (PRICES, metered, logged, percentile, price_of, simulate_caching, summarize)
from contracts import Requirement, RequirementLevel

RAW = "자격 요건\n- Python 경험\n- SQL 활용"
ANSWER = json.dumps({"requirements": [{"requirement_id": "python", "text": "Python 경험", "level": "required"}]})


def reply(text=ANSWER, model="gpt-6-luna-2026-11-01", **usage):
    usage = usage or {"input_tokens": 2000, "output_tokens": 100, "total_tokens": 2100,
                      "input_token_details": {"cache_read": 1024}}
    return AIMessage(text, usage_metadata=usage, response_metadata={"model_name": model})


class FakeModel(GenericFakeChatModel):
    """구조화된 답을 JSON 본문에서 읽는다. 콜백 경로는 실제 채팅 모델과 같다."""

    def with_structured_output(self, schema, **kwargs):
        return self | RunnableLambda(lambda message: schema.model_validate_json(message.content))


def fake(*messages) -> FakeModel:
    return FakeModel(messages=iter(messages))


class MeterTest(unittest.TestCase):
    def test_agent_node_and_trace_come_from_run_names_and_graph(self):
        llm = fake(reply(), reply())

        class S(TypedDict):
            x: str

        def node(state):
            extract_requirements(RAW, llm=llm)
            return {"x": "done"}

        graph = StateGraph(S)
        graph.add_node("step_posting", node)
        graph.add_edge(START, "step_posting")
        graph.add_edge("step_posting", END)
        with metered() as meter:
            graph.compile().invoke({"x": ""})
            extract_requirements(RAW, llm=llm)
        first, second = meter.calls
        self.assertEqual((first.agent_name, first.node_name), ("posting_extract", "step_posting"))
        self.assertEqual((second.agent_name, second.node_name), ("posting_extract", None))
        self.assertNotEqual(first.trace_id, second.trace_id)  # 실행마다 trace가 따로다
        self.assertEqual((first.input_tokens, first.output_tokens, first.cached_input_tokens), (2000, 100, 1024))
        self.assertAlmostEqual(first.cache_hit_ratio, 0.512)
        self.assertEqual(first.execution_status, "success")

    def test_cost_uses_price_table_and_cache_rates(self):
        usage = {"input_tokens": 3000, "output_tokens": 200, "total_tokens": 3200,
                 "input_token_details": {"cache_read": 1000, "cache_creation": 1500}}
        with metered() as meter:
            extract_requirements(RAW, llm=fake(reply(**usage)))
        [call] = meter.calls
        luna = PRICES["gpt-6-luna"]
        expected = (500 * luna.input + 1000 * luna.cached_input + 1500 * luna.cache_write
                    + 200 * luna.output) / 1_000_000
        self.assertAlmostEqual(call.estimated_cost, expected)
        self.assertEqual(call.cache_creation_tokens, 1500)

    def test_missing_cache_info_is_unmeasured_not_zero(self):
        usage = {"input_tokens": 1500, "output_tokens": 50, "total_tokens": 1550}
        with metered() as meter:
            extract_requirements(RAW, llm=fake(reply(**usage)))
        [call] = meter.calls
        self.assertIsNone(call.cached_input_tokens)
        self.assertIsNone(call.cache_creation_tokens)
        self.assertIsNone(call.cache_hit_ratio)
        summary = summarize(meter.calls)
        self.assertIsNone(summary.cache_hit_ratio)
        self.assertEqual(summary.cache_measured_calls, 0)

    def test_unknown_model_has_no_cost(self):
        self.assertIsNone(price_of("gpt-unknown"))
        self.assertIsNone(price_of("gpt-6-lunatic"))  # 접두어가 같아도 다른 모델이다
        self.assertIs(price_of("gpt-6-luna-2026-11-01"), PRICES["gpt-6-luna"])
        with metered() as meter:
            extract_requirements(RAW, llm=fake(reply(model="some-other-model")))
        summary = summarize(meter.calls)
        self.assertIsNone(meter.calls[0].estimated_cost)
        self.assertIsNone(summary.total_cost)
        self.assertFalse(summary.cost_complete)

    def test_retry_is_counted_as_another_call(self):
        bad = json.dumps({"requirements": [{"requirement_id": "x", "text": "원문에 없음", "level": "required"}]})
        with metered() as meter:
            extract_requirements(RAW, llm=fake(reply(bad), reply()))
        summary = summarize(meter.calls)
        self.assertEqual((summary.llm_call_count, summary.request_count), (2, 2))

    def test_error_is_recorded(self):
        class Broken(GenericFakeChatModel):
            def _generate(self, *args, **kwargs):
                raise RuntimeError("down")

        with metered() as meter, self.assertRaises(RuntimeError):
            Broken(messages=iter([])).invoke("hi")
        [call] = meter.calls
        self.assertEqual((call.execution_status, call.input_tokens, call.estimated_cost), ("error", None, None))

    def test_nested_meters_share_calls_and_outside_is_not_measured(self):
        llm = fake(reply(), reply(), reply())
        with metered() as outer:
            with metered() as inner:
                llm.invoke("a")
            llm.invoke("b")
        llm.invoke("c")
        self.assertEqual((len(inner.calls), len(outer.calls)), (1, 2))

    def test_meter_opened_inside_a_run_does_not_double_count(self):
        llm = fake(reply())

        def inside(_):
            with metered() as inner:
                llm.invoke("a")
            return inner

        with metered() as outer:
            inner = RunnableLambda(inside).invoke(None)
        self.assertEqual((len(inner.calls), len(outer.calls)), (1, 1))

    def test_summary_percentile_and_per_agent(self):
        self.assertEqual(percentile([1, 2, 3, 4, 100], 95), 100)
        self.assertEqual(percentile(range(1, 101), 95), 95)
        self.assertIsNone(percentile([], 95))
        with metered() as meter:
            extract_requirements(RAW, llm=fake(reply()))
            fake(reply()).invoke("direct")
        summary = summarize(meter.calls)
        self.assertEqual(set(summary.by_agent), {"posting_extract", "FakeModel"})
        self.assertEqual(summary.calls_per_request, 1)
        self.assertTrue(summary.cost_complete)


class LogTest(unittest.TestCase):
    def test_log_is_off_by_default_and_never_has_prompt_text(self):
        with patch.dict(os.environ, {"LLM_USAGE_LOG": ""}), logged("posting") as meter:
            self.assertIsNone(meter)
        with patch.dict(os.environ, {"LLM_USAGE_LOG": "1"}), self.assertLogs("proofit.llm_usage", logging.INFO) as logs:
            with logged("posting"):
                extract_requirements(RAW, llm=fake(reply()))
        [line] = logs.records
        record = json.loads(line.getMessage())
        self.assertEqual((record["scope"], record["agent_name"], record["input_tokens"]),
                         ("posting", "posting_extract", 2000))
        self.assertNotIn("Python 경험", line.getMessage())
        self.assertNotIn("자격 요건", line.getMessage())


class SimulationTest(unittest.TestCase):
    def test_reference_simulation(self):
        """요청당 7회, 반복 4,000토큰, 신규 1,000토큰, 캐시 읽기 90% 할인. 실측이 아니다."""
        result = simulate_caching()
        self.assertEqual(result["kind"], "simulation")
        self.assertEqual((result["input_tokens_per_request"], result["cached_tokens_per_request"]), (35000, 24000))
        self.assertAlmostEqual(result["input_cost_without_cache"], 0.0035)
        self.assertAlmostEqual(result["input_cost_with_cache"], 0.00134)
        self.assertAlmostEqual(result["saving_ratio"], 1 - 1340 / 3500)
        # 첫 호출의 반복 부분에 쓰기 요금(1.25배)을 매기면 절감이 줄어든다
        self.assertLess(simulate_caching(write_multiplier=1.25)["saving_ratio"], result["saving_ratio"])


class PromptPrefixTest(unittest.TestCase):
    """provider 캐싱은 앞부분이 같아야 맞는다. 고정 지시가 맨 앞에 있고 입력마다 바뀌지 않는지 지킨다."""

    def test_posting_extract_keeps_static_system_first(self):
        one = posting_extract._messages("공고 하나", [], None)
        two = posting_extract._messages("다른 공고", [Requirement(requirement_id="a", text="A",
                                                               level=RequirementLevel.REQUIRED)], ("{}", "이유"))
        self.assertEqual(one[0], ("system", posting_extract.INSTRUCTIONS))
        self.assertEqual(one[0], two[0])
        self.assertEqual(one[1][0], "human")
        # 재시도는 직전 요청 뒤에 붙인다. 앞부분이 첫 요청과 같아 캐시를 다시 쓸 수 있다
        retry = posting_extract._messages("공고 하나", [], ("{}", "이유"))
        self.assertEqual(retry[:2], one)

    def test_static_instructions_have_no_volatile_values(self):
        for text in (posting_extract.INSTRUCTIONS, strategy.INSTRUCTIONS):
            self.assertNotRegex(text, r"20\d\d-\d\d-\d\d|\d\d:\d\d")
