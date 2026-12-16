"""모델 선택과 Deep Agents 요청 형식을 실제 API 호출 없이 검증한다."""
import json
import os
import socket
import unittest
from unittest.mock import Mock, patch

import anthropic
import httpx
from anthropic.types import Message
from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI

from backend.app.agents import fit_search, portfolio, posting_extract, strategy
from backend.tests.test_fit_search import CHUNK, RAG, FakeEmbeddings, FakeModel, item, review
from backend.app.agents.base import AgentFailure
from contracts import MatchStatus

# Anthropic 구조화 출력이 받지 않는 키워드(공식 문서의 JSON Schema Limitations).
# SDK의 parse()는 이런 제약을 빼고 보내지만, langchain-anthropic은 스키마를 그대로 보낸다.
UNSUPPORTED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
               "minLength", "maxLength", "maxItems", "uniqueItems", "contains", "minContains", "maxContains",
               "prefixItems", "patternProperties", "unevaluatedProperties", "propertyNames"}


def unsupported(schema, path="$", refs=()):
    """구조화 출력 스키마에서 API가 거부할 곳을 모은다. 재귀 $ref와 false가 아닌 additionalProperties도 본다."""
    found = []
    if isinstance(schema, dict):
        found += [f"{path}.{key}" for key in UNSUPPORTED & schema.keys()]
        if schema.get("minItems", 0) > 1:
            found.append(f"{path}.minItems")
        if schema.get("type") == "object" or "properties" in schema:
            if schema.get("additionalProperties") is not False:
                found.append(f"{path}.additionalProperties")
        ref = schema.get("$ref")
        if ref and ref in refs:
            found.append(f"{path}.$ref(재귀)")
        for key, value in schema.items():
            found += unsupported(value, f"{path}.{key}", (*refs, ref) if ref else refs)
    elif isinstance(schema, list):
        for i, value in enumerate(schema):
            found += unsupported(value, f"{path}[{i}]", refs)
    return found


def status_error(cls, code):
    response = httpx.Response(code, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return cls("오류", response=response, body=None)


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
        self.assertEqual(search.max_retries, 2)
        for model in [reviewer, posting_extract.default_llm(), strategy.default_llm(), portfolio.default_llm()]:
            self.assertIsInstance(model, ChatOpenAI)
            self.assertEqual(model.model_name, "test-openai")

    def test_invalid_configuration_and_empty_evidence(self):
        # 설정 오류는 HOLD(AgentFailure)가 아니라 서버 시작 오류다
        self.assertFalse(issubclass(fit_search.ModelConfigError, AgentFailure))
        os.environ["LLM_PROVIDER"] = "anthropic"
        with self.assertRaisesRegex(fit_search.ModelConfigError, "LLM_PROVIDER"):
            fit_search._fit_models()
        os.environ["LLM_PROVIDER"] = "hybrid"
        del os.environ["ANTHROPIC_API_KEY"]
        with self.assertRaisesRegex(fit_search.ModelConfigError, "ANTHROPIC_API_KEY"):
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
            self.assertEqual(unsupported(call["output_config"]["format"]["schema"]), [])
            self.assertEqual(call["output_config"]["effort"], "medium")
            self.assertEqual(call["max_tokens"], 8000)
        self.assertIn(line, str(calls[1]["messages"]))
        self.assertEqual(len(reviewer.seen), 1)
        self.assertEqual(result.match.status, MatchStatus.CONFIRMED)
        self.assertEqual(result.match.evidence_ids, ["chunk"])

    def test_server_refuses_to_start_with_bad_model_config(self):
        from backend.app.api.live import create_live_app
        os.environ["LLM_PROVIDER"] = "hybird"
        with self.assertRaisesRegex(fit_search.ModelConfigError, "LLM_PROVIDER"):
            create_live_app()

    def test_transient_sonnet_errors_become_hold(self):
        """429·529·연결 오류는 AgentFailure라서 총괄이 HOLD로 알리고 같은 사건을 다시 받을 수 있다."""
        os.environ["LLM_PROVIDER"] = "hybrid"
        request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        for error in (status_error(anthropic.RateLimitError, 429), status_error(anthropic.OverloadedError, 529),
                      anthropic.APIConnectionError(request=request)):
            with self.subTest(type(error).__name__), \
                    patch("anthropic.resources.messages.Messages.create", side_effect=error), \
                    patch.object(fit_search, "openai_llm", return_value=FakeModel(responses=[], seen=[])), \
                    patch.object(fit_search, "default_embeddings", return_value=FakeEmbeddings()):
                with self.assertRaises(fit_search.FitSearchError) as raised:
                    fit_search.find_support([RAG], [CHUNK])
                self.assertIsInstance(raised.exception, AgentFailure)

    def test_permanent_sonnet_errors_are_not_hidden_as_hold(self):
        """스키마 거부(400)나 키 오류(401)는 다시 보내도 같다. HOLD로 숨기지 않고 그대로 드러낸다."""
        os.environ["LLM_PROVIDER"] = "hybrid"
        for error in (status_error(anthropic.BadRequestError, 400), status_error(anthropic.AuthenticationError, 401)):
            with self.subTest(type(error).__name__), \
                    patch("anthropic.resources.messages.Messages.create", side_effect=error), \
                    patch.object(fit_search, "openai_llm", return_value=FakeModel(responses=[], seen=[])), \
                    patch.object(fit_search, "default_embeddings", return_value=FakeEmbeddings()):
                with self.assertRaises(type(error)):
                    fit_search.find_support([RAG], [CHUNK])
