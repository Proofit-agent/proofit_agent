"""LLM 호출마다 토큰, 캐시, 추정 비용, 응답 시간을 잰다(#106).

에이전트 코드를 고치지 않는다. `metered()` 안에서 일어나는 모든 LangChain 호출에 콜백이 붙는다
(langchain_core의 configure hook). 값은 LangChain `usage_metadata`와 응답 메타데이터에서 읽는다.

    with metered() as meter:
        extract_requirements(raw_text)
    meter.calls  # LLMCall 목록
    summarize(meter.calls)

- trace_id는 가장 바깥 실행의 run_id다. LANGSMITH_TRACING이 켜져 있으면 LangSmith의 trace ID와 같다.
- 캐시 정보가 응답에 없으면 0이 아니라 None(미측정)이다.
- 비용은 측정한 토큰 × PRICES의 공개 가격표로 계산한 추정치다. 가격표에 없는 모델은 None(미측정)이다.
- 프롬프트, 답, 키, 세션·사용자 ID는 기록하지 않는다.
"""
import json
import logging
import math
import os
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from langchain_core.tracers.context import register_configure_hook

log = logging.getLogger("proofit.llm_usage")

# 에이전트가 invoke에 붙인 run_name. 호출의 조상 중 처음 만나는 이름을 agent_name으로 쓴다
AGENT_RUN_NAMES = ("fit_search_review", "fit_search", "posting_extract", "strategy", "portfolio")


@dataclass(frozen=True)
class Price:
    """USD / 1M 토큰. cache_write가 None이면 그 모델은 캐시 쓰기 요금이 없다고 본다."""

    input: float
    cached_input: float
    output: float
    cache_write: float | None
    source: str


# 공개 가격표에서 확인한 값만 넣는다. 확인하지 못한 모델은 넣지 않는다(비용 미측정).
# OpenAI: https://developers.openai.com/api/docs/pricing (2026-12-18 확인, Standard, 272K 이하 문맥).
# cache_write는 30분 보관 쓰기 요금이다.
PRICES: dict[str, Price] = {
    "gpt-6-luna": Price(input=0.10, cached_input=0.01, output=0.50, cache_write=0.125,
                        source="developers.openai.com/api/docs/pricing 2026-12-18"),
    # hybrid 모드의 근거 탐색 모델. Anthropic 모델 표(2026-11-03 기준). cache_write는 5분 쓰기(입력 × 1.25)
    "claude-sonnet-5-5": Price(input=2.00, cached_input=0.10, output=10.00, cache_write=2.50,
                               source="Anthropic Claude API 모델 표 2026-11-03"),
}


def price_of(model: str | None) -> Price | None:
    """날짜가 붙은 스냅샷 이름(gpt-6-luna-2026-11-01)도 가장 긴 접두어로 찾는다."""
    if not model:
        return None
    matches = [name for name in PRICES if model == name or model.startswith(name + "-")]
    return PRICES[max(matches, key=len)] if matches else None


@dataclass
class LLMCall:
    agent_name: str
    node_name: str | None
    trace_id: str
    run_id: str
    model_name: str | None
    provider: str | None
    input_tokens: int | None
    output_tokens: int | None
    cached_input_tokens: int | None  # None: 응답에 캐시 정보가 없다(미측정)
    cache_creation_tokens: int | None  # None: 응답에 캐시 쓰기 정보가 없다(미측정)
    cache_hit_ratio: float | None
    estimated_cost: float | None  # USD. None: 가격표에 없는 모델이거나 토큰 미측정
    latency_ms: float
    execution_status: str  # success | error
    llm_call_count: int = 1
    cost_basis: str | None = None  # 비용을 계산한 가격표 출처


def _cost(price: Price | None, input_tokens: int | None, output_tokens: int | None,
          cached: int | None, created: int | None) -> float | None:
    if price is None or input_tokens is None or output_tokens is None:
        return None
    cached, created = cached or 0, created or 0
    # 캐시 쓰기는 더하는 요금이 아니다. 입력 토큰마다 일반·캐시 읽기·캐시 쓰기 요금 중 하나가 붙는다
    plain = max(input_tokens - cached - created, 0)
    write_rate = price.cache_write if price.cache_write is not None else price.input
    return (plain * price.input + cached * price.cached_input + created * write_rate
            + output_tokens * price.output) / 1_000_000


def _usage(response: LLMResult) -> tuple[dict | None, dict]:
    """(usage_metadata, response_metadata). 채팅 모델이 아니면 llm_output의 값을 쓴다."""
    for generations in response.generations:
        for generation in generations:
            message = getattr(generation, "message", None)
            if message is not None:
                return getattr(message, "usage_metadata", None), dict(getattr(message, "response_metadata", {}) or {})
    return None, dict(response.llm_output or {})


class UsageMeter(BaseCallbackHandler):
    """한 측정 구간의 콜백. 스레드에서 도구를 함께 돌려도 안전하게 잠근다."""

    run_inline = True

    def __init__(self, parent: "UsageMeter | None" = None):
        self.calls: list[LLMCall] = []
        self._parent = parent
        self._lock = threading.Lock()
        self._runs: dict[UUID, tuple[UUID | None, str | None]] = {}  # run_id → (부모, 이름)
        self._recorded: set[str] = set()  # 같은 호출을 직접 받고 안쪽 측정에서도 넘겨받을 수 있다
        self._started: dict[UUID, tuple[float, str | None, str | None, str | None]] = {}

    # --- 실행 계보 ---
    def _remember(self, run_id: UUID, parent_run_id: UUID | None, name: str | None) -> None:
        with self._lock:
            self._runs.setdefault(run_id, (parent_run_id, name))

    def _lineage(self, run_id: UUID) -> tuple[str, str]:
        """(agent_name, trace_id)."""
        agent, current, root, seen = None, run_id, run_id, set()
        while current is not None and current not in seen:
            seen.add(current)
            root = current
            parent, name = self._runs.get(current, (None, None))
            if agent is None and name in AGENT_RUN_NAMES:
                agent = name
            if parent is None:
                break
            current = parent
        root_name = self._runs.get(root, (None, None))[1]
        return agent or root_name or "unknown", str(root)

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kwargs: Any) -> None:
        name = kwargs.get("name") or (serialized or {}).get("name")
        self._remember(run_id, parent_run_id, name)

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, **kwargs: Any) -> None:
        self._remember(run_id, parent_run_id, kwargs.get("name") or (serialized or {}).get("name"))

    # --- 모델 호출 ---
    def _start(self, serialized, run_id, parent_run_id, metadata, kwargs) -> None:
        params = kwargs.get("invocation_params") or {}
        metadata = metadata or {}
        self._remember(run_id, parent_run_id, kwargs.get("name") or (serialized or {}).get("name"))
        model = params.get("model") or params.get("model_name") or metadata.get("ls_model_name")
        with self._lock:
            self._started[run_id] = (time.perf_counter(), metadata.get("langgraph_node"), model,
                                     metadata.get("ls_provider"))

    def on_chat_model_start(self, serialized, messages, *, run_id, parent_run_id=None, metadata=None,
                            **kwargs: Any) -> None:
        self._start(serialized, run_id, parent_run_id, metadata, kwargs)

    def on_llm_start(self, serialized, prompts, *, run_id, parent_run_id=None, metadata=None, **kwargs: Any) -> None:
        self._start(serialized, run_id, parent_run_id, metadata, kwargs)

    def _finish(self, run_id: UUID, response: LLMResult | None, status: str) -> None:
        with self._lock:
            started = self._started.pop(run_id, None)
        if started is None:
            return
        began, node, model, provider = started
        usage, meta = _usage(response) if response is not None else (None, {})
        model = meta.get("model_name") or meta.get("model") or model
        details = (usage or {}).get("input_token_details") or {}
        input_tokens = usage.get("input_tokens") if usage else None
        output_tokens = usage.get("output_tokens") if usage else None
        cached = details.get("cache_read")
        created = details.get("cache_creation")
        ratio = cached / input_tokens if cached is not None and input_tokens else None
        price = price_of(model)
        agent, trace = self._lineage(run_id)
        self._add(LLMCall(
            agent_name=agent, node_name=node, trace_id=trace, run_id=str(run_id), model_name=model,
            provider=provider, input_tokens=input_tokens, output_tokens=output_tokens, cached_input_tokens=cached,
            cache_creation_tokens=created, cache_hit_ratio=ratio,
            estimated_cost=_cost(price, input_tokens, output_tokens, cached, created),
            latency_ms=round((time.perf_counter() - began) * 1000, 1), execution_status=status,
            cost_basis=price.source if price else None))

    def _add(self, call: LLMCall) -> None:
        with self._lock:
            if call.run_id in self._recorded:
                return
            self._recorded.add(call.run_id)
            self.calls.append(call)
        if self._parent is not None:
            self._parent._add(call)

    def on_llm_end(self, response: LLMResult, *, run_id, **kwargs: Any) -> None:
        self._finish(run_id, response, "success")

    def on_llm_error(self, error: BaseException, *, run_id, **kwargs: Any) -> None:
        self._finish(run_id, None, "error")


_current: ContextVar[UsageMeter | None] = ContextVar("proofit_llm_usage_meter", default=None)
register_configure_hook(_current, inheritable=True)


@contextmanager
def metered(meter: UsageMeter | None = None) -> Iterator[UsageMeter]:
    """안쪽의 모든 LangChain 호출을 잰다. 겹쳐 쓰면 안쪽 기록이 바깥에도 남는다."""
    meter = meter or UsageMeter(parent=_current.get())
    token = _current.set(meter)
    try:
        yield meter
    finally:
        _current.reset(token)


def logging_enabled() -> bool:
    return os.getenv("LLM_USAGE_LOG", "").strip().lower() in ("1", "true", "yes", "on")


@contextmanager
def logged(scope: str) -> Iterator[UsageMeter | None]:
    """LLM_USAGE_LOG가 켜져 있으면 호출마다 JSON 한 줄을 남긴다. 꺼져 있으면 아무것도 붙이지 않는다."""
    if not logging_enabled():
        yield None
        return
    with metered() as meter:
        try:
            yield meter
        finally:
            for call in meter.calls:
                log.info(json.dumps({"scope": scope, **asdict(call)}, ensure_ascii=False))


# --- 집계 ---

def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def percentile(values: Iterable[float], p: float) -> float | None:
    """최근접 순위 방식. 값이 없으면 None."""
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[max(math.ceil(p / 100 * len(ordered)) - 1, 0)]


@dataclass
class Summary:
    llm_call_count: int
    request_count: int
    calls_per_request: float | None
    avg_input_tokens: float | None
    avg_output_tokens: float | None
    avg_cached_input_tokens: float | None  # 캐시 정보가 있는 호출만. 없으면 None
    avg_cache_creation_tokens: float | None
    cache_hit_ratio: float | None  # 캐시 정보가 있는 호출의 캐시 읽기 토큰 합 / 입력 토큰 합
    cache_measured_calls: int
    total_cost: float | None  # 비용을 잴 수 있는 호출만 더했다. 하나라도 빠지면 cost_complete=False
    cost_per_request: float | None
    cost_complete: bool
    avg_latency_ms: float | None
    p95_latency_ms: float | None
    error_count: int
    by_agent: dict[str, dict] = field(default_factory=dict)


def summarize(calls: list[LLMCall], *, by_agent: bool = True) -> Summary:
    ok = [c for c in calls if c.input_tokens is not None]
    cached = [c for c in ok if c.cached_input_tokens is not None]
    created = [c for c in ok if c.cache_creation_tokens is not None]
    costs = [c.estimated_cost for c in calls if c.estimated_cost is not None]
    requests = len({c.trace_id for c in calls})
    total = sum(costs) if costs else None
    cached_input = sum(c.input_tokens for c in cached)
    summary = Summary(
        llm_call_count=len(calls), request_count=requests,
        calls_per_request=len(calls) / requests if requests else None,
        avg_input_tokens=_mean([c.input_tokens for c in ok]),
        avg_output_tokens=_mean([c.output_tokens for c in ok if c.output_tokens is not None]),
        avg_cached_input_tokens=_mean([c.cached_input_tokens for c in cached]),
        avg_cache_creation_tokens=_mean([c.cache_creation_tokens for c in created]),
        cache_hit_ratio=sum(c.cached_input_tokens for c in cached) / cached_input if cached_input else None,
        cache_measured_calls=len(cached),
        total_cost=total, cost_per_request=total / requests if total is not None and requests else None,
        cost_complete=bool(calls) and len(costs) == len(calls),
        avg_latency_ms=_mean([c.latency_ms for c in calls]),
        p95_latency_ms=percentile([c.latency_ms for c in calls], 95),
        error_count=sum(c.execution_status != "success" for c in calls),
    )
    if by_agent:
        for agent in sorted({c.agent_name for c in calls}):
            part = summarize([c for c in calls if c.agent_name == agent], by_agent=False)
            summary.by_agent[agent] = {k: v for k, v in asdict(part).items() if k != "by_agent"}
    return summary


# --- 참고 시뮬레이션 (실측 아님) ---

def simulate_caching(calls: int = 7, repeated: int = 4000, new: int = 1000, read_discount: float = 0.9,
                     input_price: float = PRICES["gpt-6-luna"].input,
                     write_multiplier: float | None = None) -> dict:
    """요청 하나에서 calls번 호출하고, 매번 repeated 토큰이 반복되고 new 토큰이 새로 붙는다고 가정한다.

    첫 호출은 반복 부분을 캐시에 쓰고, 나머지 호출은 그 부분을 캐시에서 읽는다. write_multiplier를 주면
    첫 호출의 반복 부분에 쓰기 요금(입력 단가 × 배수)을 매긴다. 입력 비용만 비교한다(출력은 캐싱과 무관).
    """
    per_call = repeated + new
    without = calls * per_call * input_price / 1_000_000
    first = (repeated * input_price * (write_multiplier or 1) + new * input_price) / 1_000_000
    rest = (calls - 1) * (repeated * input_price * (1 - read_discount) + new * input_price) / 1_000_000
    with_cache = first + rest
    return {"kind": "simulation", "calls": calls, "input_tokens_per_request": calls * per_call,
            "cached_tokens_per_request": (calls - 1) * repeated,
            "cache_hit_ratio": (calls - 1) * repeated / (calls * per_call),
            "input_cost_without_cache": without, "input_cost_with_cache": with_cache,
            "saving_ratio": 1 - with_cache / without}
