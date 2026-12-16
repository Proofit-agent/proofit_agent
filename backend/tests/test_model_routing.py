"""모델 선택과 Deep Agents 요청 형식을 실제 API 호출 없이 검증한다."""
import json
import os
import socket
import unittest
from unittest.mock import Mock, patch

from anthropic.types import Message
from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI

from backend.app.agents import fit_search, portfolio, posting_extract, strategy
from backend.tests.test_fit_search import CHUNK, RAG, FakeEmbeddings, FakeModel, item, review
from contracts import MatchStatus


class ModelRoutingTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "OPENAI_API_KEY": "test", "ANTHROPIC_API_KEY": "test",
            "OPENAI_MODEL": "test-openai", "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
        }, clear=True))
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("외부 연결 금지")))

    def test_two_keys_do_not_enable_sonnet(self):
        for mode in (None, "", "openai"):
            if mode is not None:
                os.environ["LLM_PROVIDER"] = mode
            search, reviewer = fit_search._fit_models()
            self.assertIsInstance(search, ChatOpenAI)
            self.assertEqual(search.model_name, "test-openai")
            self.assertIs(search, reviewer)

    def test_only_deep_agent_uses_sonnet(self):
        os.environ["LLM_PROVIDER"] = "hybrid"
        search, reviewer = fit_search._fit_models()
        self.assertIsInstance(search, ChatAnthropic)
        self.assertEqual(search.model, "claude-sonnet-5-5")
        self.assertEqual(search.max_retries, 0)
        for model in [reviewer, posting_extract.default_llm(), strategy.default_llm(), portfolio.default_llm()]:
            self.assertIsInstance(model, ChatOpenAI)
            self.assertEqual(model.model_name, "test-openai")

    def test_invalid_configuration_and_empty_evidence(self):
        os.environ["LLM_PROVIDER"] = "anthropic"
        with self.assertRaisesRegex(fit_search.FitSearchError, "LLM_PROVIDER"):
            fit_search._fit_models()
        os.environ["LLM_PROVIDER"] = "hybrid"
        del os.environ["ANTHROPIC_API_KEY"]
        with self.assertRaisesRegex(fit_search.FitSearchError, "ANTHROPIC_API_KEY"):
            fit_search._fit_models()
        result, = fit_search.find_support([RAG], [])
        self.assertEqual(result.match.status, MatchStatus.UNVERIFIED)

    def test_sonnet_tools_native_schema_and_openai_review(self):
        os.environ["LLM_PROVIDER"] = "hybrid"
        calls = []
        line = "feat: 제목 기준 청킹"

        def respond(**payload):
            calls.append(payload)
            self.assertLessEqual(len(calls), 2)
            if len(calls) == 1:
                content = [{"type": "tool_use", "id": "tool1", "name": "read_evidence",
                            "input": {"evidence_id": "chunk"}}]
            else:
                text = json.dumps({"requirements": [item("rag", ("chunk", line))]})
                content = [{"type": "text", "text": text}]
            message = Message(id="msg_1", type="message", role="assistant", model=fit_search.SONNET,
                              content=content, stop_reason="tool_use" if len(calls) == 1 else "end_turn",
                              usage={"input_tokens": 1, "output_tokens": 5})
            return Mock(headers={}, parse=Mock(return_value=message))

        reviewer = FakeModel(responses=[review(0)], seen=[])
        with patch("anthropic.resources.messages.Messages.create", side_effect=respond), \
                patch.object(fit_search, "openai_llm", return_value=reviewer), \
                patch.object(fit_search, "default_embeddings", return_value=FakeEmbeddings()) as embeddings:
            result, = fit_search.find_support([RAG], [CHUNK])
        embeddings.assert_called_once()
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertNotIn("tool_choice", call)
            self.assertEqual(call["output_config"]["format"]["type"], "json_schema")
            self.assertEqual(call["output_config"]["effort"], "medium")
            self.assertEqual(call["max_tokens"], 8000)
        self.assertIn(line, str(calls[1]["messages"]))
        self.assertEqual(len(reviewer.seen), 1)
        self.assertEqual(result.match.status, MatchStatus.CONFIRMED)
        self.assertEqual(result.match.evidence_ids, ["chunk"])
