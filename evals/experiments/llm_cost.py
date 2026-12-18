"""LLM 토큰·비용·응답 시간 측정(#106). 같은 예제, 같은 모델, 같은 기준으로 전후를 잰다.

측정 대상(예제 데이터와 정답지가 있는 경로만):
- posting_extract: data/examples/jobs 공고 5건(posting_extract.CASES). 정답지 requirements.json과 문구·구분을 비교한다
- strategy: 예제 D9 대비 팩 1건. 코드 검사(근거 ID, 수치, 질문 3개)를 통과했는지 본다
- fit_search(--with-fit): 예제 사용자 A × edu-ai-service V1. A 담당 코드라 고치지 않고 호출만 잰다

같은 입력을 --repeat번 보낸다. 첫 번째를 cold, 나머지를 warm으로 나눠 캐시 읽기를 비교한다.
(직전 30분 안에 같은 프롬프트를 보냈다면 첫 번째도 캐시를 읽을 수 있다. 결과의 cache_read가 실제 값이다)

비용은 측정한 토큰 × backend/app/llm/usage.py의 공개 가격표로 계산한 추정치다. 임베딩 호출은 LangChain
콜백을 거치지 않아 여기서 재지 않는다(미측정).

    python -m evals.experiments.llm_cost --dry-run            # API를 부르지 않고 예상 호출 수와 비용만 본다
    python -m evals.experiments.llm_cost --repeat 2 [--with-fit] [--out evals/results/llm-cost-YYYY-MM-DD.json]
    python -m evals.experiments.llm_cost --workflow-only      # API 없이 재사용 전후의 호출 수만 센다

.env에 OPENAI_API_KEY가 있어야 실제 측정이 돈다.
"""
import argparse
import json
import logging
import os
import sys
import threading
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.runnables import RunnableLambda

from backend.app.agents import posting_extract
from backend.app.agents.posting_extract import CASES, DEFAULT_MODEL, JOBS, ExtractionError, _body, _load_env, \
    _normalized, extract_requirements
from backend.app.llm.usage import metered, price_of, simulate_caching, summarize
from contracts import Requirement

RESULTS = Path(__file__).resolve().parents[1] / "results"


def _answers() -> dict[str, list[Requirement]]:
    rows = json.loads((JOBS / "requirements.json").read_text(encoding="utf-8"))["postings"]
    return {name: [Requirement(**r) for r in items] for name, items in rows.items()}


def extraction_quality(expected: list[Requirement], got: list[Requirement]) -> dict:
    """정답지와 문구가 같은 요건 수, 그중 구분(필수·우대·기술)이 같은 수."""
    want = {_normalized(r.text): r for r in expected}
    have = {_normalized(r.text): r for r in got}
    same = want.keys() & have.keys()
    return {"expected": len(want), "extracted": len(have), "text_match": len(same),
            "level_match": sum(want[t].level == have[t].level for t in same),
            "recall": len(same) / len(want) if want else None,
            "precision": len(same) / len(have) if have else None}


def _d9_state():
    from backend.app.agents.fake import EXAMPLES, _evidence, _posting, _user
    from contracts import Citation, Preparation, RequirementMatch, SourceType

    expected = json.loads((EXAMPLES / "expected" / "expected.json").read_text(encoding="utf-8"))
    items = _evidence()
    matches = [RequirementMatch(**m) for m in expected["pack_for_D9"]["matches"]]
    posting = _posting("edu-ai-service", 1)
    own = [items[i] for i in ("RAG-CHUNK", "RAG-TABLE")]
    # strategy.main()과 같은 입력: 이번 사건에서 다시 판단한 요건은 공고 인용으로 남는다(#99)
    state = {
        "run_id": "d9", "posting": posting, "matches": matches, "preparation": Preparation(),
        "evidence": [items["TEAM-README"], *own],
        "citations": [Citation(source_type=SourceType.POSTING, source_id=posting.posting_id,
                               source_version=str(posting.version), location=r.requirement_id, quote=r.text)
                      for r in posting.requirements if r.requirement_id in ("rag-pipeline", "python-llm-api")]
        + [Citation(source_type=SourceType.EVIDENCE, source_id=e.evidence_id, source_version=e.version,
                    location=e.location, quote=e.excerpt.splitlines()[0]) for e in own],
    }
    return state, _user("A-start")["resume_sentence"]


def _fit_inputs():
    from backend.app.agents.fake import _evidence, _posting, _user

    user, items = _user("A"), _evidence()
    mine = [items[i] for i in user["registered_evidence_ids"] if items[i].author_id in user["confirmed_author_ids"]]
    return _posting("edu-ai-service", 1).requirements, mine


# --- 실제 측정 ---

def _timed(fn):
    began = time.perf_counter()
    try:
        return fn(), None, (time.perf_counter() - began) * 1000
    except Exception as error:  # 실패도 결과로 남긴다(측정을 멈추지 않는다)
        return None, f"{type(error).__name__}: {error}", (time.perf_counter() - began) * 1000


def run(repeat: int, with_fit: bool) -> dict:
    from backend.app.agents.strategy import write_pack

    answers, rows, quality = _answers(), [], []
    tasks = [(f"posting_extract:{name}", "posting_extract",
              (lambda n=name, b=before: extract_requirements(_body(n), answers.get(b))), name)
             for name, before in CASES]
    state, before = _d9_state()
    tasks.append(("strategy:D9", "strategy", lambda: write_pack(state, before), None))
    if with_fit:
        from backend.app.agents.fit_search import find_support
        requirements, mine = _fit_inputs()
        tasks.append(("fit_search:A-edu-ai-v1", "fit_search", lambda: find_support(requirements, mine), None))
    for attempt in range(repeat):
        phase = "cold" if attempt == 0 else "warm"
        for case, agent, fn, answer_key in tasks:
            # 한 작업(재시도, 인용 검토 포함)을 한 trace로 묶어 요청당 호출 수와 비용을 센다
            task = RunnableLambda(lambda _, f=fn: f()).with_config(run_name=f"eval:{case}")
            with metered() as meter:
                result, error, wall = _timed(lambda t=task: t.invoke(None))
            for call in meter.calls:
                rows.append({"case": case, "phase": phase, "attempt": attempt, **asdict(call)})
            item = {"case": case, "agent": agent, "phase": phase, "attempt": attempt, "error": error,
                    "request_ms": round(wall, 1), "llm_calls": len(meter.calls)}
            if answer_key and result is not None:
                item |= extraction_quality(answers[answer_key], result)
            if agent == "strategy":
                item["checks_passed"] = result is not None  # write_pack은 근거·수치·질문 검사를 통과해야 답을 준다
            if agent == "fit_search" and result is not None:
                item["statuses"] = {s.match.requirement_id: s.match.status.value for s in result}
            quality.append(item)
            print(f"[{phase}] {case}: 호출 {len(meter.calls)}회, {wall:.0f}ms" + (f" 실패: {error}" if error else ""))
    return {"calls": rows, "requests": quality, **summaries(rows)}


TASK_AGENT = {"posting_extract": "posting_extract", "strategy": "strategy", "fit_search": "fit_search"}


def summaries(rows: list[dict]) -> dict:
    """요청 = 작업 하나의 한 번 실행(case, attempt). Deep Agents 안의 호출은 바깥 실행과 계보가 끊길 때가 있어
    (hybrid 실측에서 agent_name=unknown) trace_id 대신 작업으로 묶고, 이름을 모르는 호출은 작업의 에이전트로 본다."""
    calls = []
    for r in rows:
        values = {k: v for k, v in r.items() if k not in ("case", "phase", "attempt")}
        values["trace_id"] = f"{r['case']}#{r['attempt']}"
        if values["agent_name"] not in TASK_AGENT.values() and values["agent_name"] != "fit_search_review":
            values["agent_name"] = TASK_AGENT.get(r["case"].split(":")[0], values["agent_name"])
        calls.append(SimpleNamespace(**values))
    by_phase = {p: asdict(summarize([c for c, r in zip(calls, rows) if r["phase"] == p]))
                for p in ("cold", "warm") if any(r["phase"] == p for r in rows)}
    return {"summary": asdict(summarize(calls)), "by_phase": by_phase}


def resummarize(path: Path) -> dict:
    """저장한 결과를 API 없이 다시 집계한다. 비용은 지금 가격표로 다시 계산한다."""
    from backend.app.llm.usage import _cost

    report = json.loads(path.read_text(encoding="utf-8"))
    rows = report["measured"]["calls"]
    for r in rows:
        price = price_of(r["model_name"])
        r["estimated_cost"] = _cost(price, r["input_tokens"], r["output_tokens"], r["cached_input_tokens"],
                                    r["cache_creation_tokens"])
        r["cost_basis"] = price.source if price else None
    report["measured"] |= summaries(rows)
    return report


# --- 실행 전 추정 (API를 부르지 않는다) ---

def estimate(repeat: int, with_fit: bool) -> dict:
    """프롬프트를 o200k_base로 센 추정. 실제 모델의 토크나이저와 다를 수 있다. 재시도는 넣지 않았다."""
    import tiktoken

    from backend.app.agents import strategy

    enc = tiktoken.get_encoding("o200k_base")
    answers = _answers()

    def tokens(messages) -> int:
        return sum(len(enc.encode(text)) + 4 for _, text in messages)

    items = []
    for name, before in CASES:
        prompt = tokens(posting_extract._messages(_body(name), answers.get(before) or [], None))
        output = len(enc.encode(json.dumps([r.model_dump(mode="json") for r in answers[name]], ensure_ascii=False)))
        items.append({"case": name, "calls": 1, "input_tokens": prompt, "output_tokens": output})
    state, before = _d9_state()
    plan = strategy._plan(state)
    items.append({"case": "strategy:D9", "calls": 1, "input_tokens": tokens(strategy._messages(state, plan, before, None)),
                  "output_tokens": 600})
    if with_fit:
        # Deep Agents 반복 호출은 미리 셀 수 없다. 가정: 15회 × 평균 12,000 입력, 400 출력 (추정)
        items.append({"case": "fit_search (가정)", "calls": 16, "input_tokens": 15 * 12000 + 2000,
                      "output_tokens": 15 * 400 + 300})
    model = os.environ.get("OPENAI_MODEL", DEFAULT_MODEL)
    price = price_of(model)
    per_run_in = sum(i["input_tokens"] for i in items)
    per_run_out = sum(i["output_tokens"] for i in items)
    calls = sum(i["calls"] for i in items) * repeat
    # 상한: 캐시 할인 없이, 모든 입력에 캐시 쓰기 요금(1.25배)이 붙고, 모든 호출이 한 번씩 재시도한다고 본다
    upper = plain = None  # 가격표에 없는 모델은 비용 미측정
    if price:
        write = price.cache_write if price.cache_write is not None else price.input
        upper = 2 * repeat * (per_run_in * write + per_run_out * price.output) / 1_000_000
        plain = repeat * (per_run_in * price.input + per_run_out * price.output) / 1_000_000
    return {"kind": "estimate", "model": model, "repeat": repeat,
            "items": items, "llm_calls": calls, "input_tokens": per_run_in * repeat,
            "output_tokens": per_run_out * repeat, "cost_usd": plain, "cost_usd_upper_bound": upper}


# --- 워크플로 비교 (API를 부르지 않는다) ---

def workflow_compare() -> dict:
    """뒤 단계가 실패한 공고를 같은 원문으로 다시 보낼 때 공고 추출 호출 수. 재사용 켬/끔."""
    from backend.app.agents.base import AgentFailure
    from backend.app.agents.experience import experience_agent
    from backend.app.agents.fake import FAKE_AGENTS
    from backend.app.graph.orchestrator import memory_checkpointer
    from backend.app.services.outbox import MemoryOutbox
    from backend.app.services.postings import SavedPostings
    from backend.app.services.profiles import MemoryProfiles

    result = {}
    logging.getLogger("backend.app.graph.orchestrator").setLevel(logging.ERROR)  # 일부러 낸 실패 경고는 숨긴다
    for flag in ("0", "1"):
        calls = []

        def extract(raw_text, previous, llm):
            calls.append(raw_text)
            return [Requirement(requirement_id="survey", text="설문 분석", level="required")]

        def fit(state):
            raise AgentFailure("일시 실패")

        profiles = MemoryProfiles()
        sessions = SimpleNamespace(valid=lambda sid: True, lock=threading.RLock())
        agents = replace(FAKE_AGENTS, experience=experience_agent(profiles), fit=fit)
        service = SavedPostings(agents, profiles, MemoryOutbox(), memory_checkpointer(), sessions)
        with patch.dict(os.environ, {"PROOFIT_REUSE_EXTRACTION": flag}), \
                patch("backend.app.services.postings.extract_requirements", extract):
            for _ in range(3):
                service.receive_text("s", "A", posting_id="job", company="가상 회사", position="기획",
                                     raw_text="설문 분석", deadline=None, expected_version=0)
        result["reuse_on" if flag == "1" else "reuse_off"] = {"submissions": 3, "extraction_calls": len(calls)}
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--with-fit", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--workflow-only", action="store_true")
    parser.add_argument("--label", default="baseline", help="결과에 남길 이름(baseline, optimized 등)")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--resummarize", type=Path, help="저장한 결과 파일을 API 없이 다시 집계해 덮어쓴다")
    args = parser.parse_args()
    if args.resummarize:
        text = json.dumps(resummarize(args.resummarize), ensure_ascii=False, indent=1, default=str)
        args.resummarize.write_text(text + "\n", encoding="utf-8")
        print(f"다시 집계: {args.resummarize}")
        return
    _load_env()
    report = {"created_at": datetime.now(timezone.utc).isoformat(), "label": args.label,
              "model": os.environ.get("OPENAI_MODEL", DEFAULT_MODEL),
              "price": (lambda p: asdict(p) if p else None)(price_of(os.environ.get("OPENAI_MODEL", DEFAULT_MODEL))),
              "flags": {"PROOFIT_REUSE_EXTRACTION": os.environ.get("PROOFIT_REUSE_EXTRACTION", "1")},
              "workflow": workflow_compare(),
              "simulation": {"plain": simulate_caching(), "with_write_1.25x": simulate_caching(write_multiplier=1.25)}}
    if args.dry_run:
        report["estimate"] = estimate(args.repeat, args.with_fit)
    elif not args.workflow_only:
        if not os.environ.get("OPENAI_API_KEY"):
            sys.exit(".env나 환경변수에 OPENAI_API_KEY가 필요하다.")
        report["measured"] = run(args.repeat, args.with_fit)
    text = json.dumps(report, ensure_ascii=False, indent=1, default=str)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
        print(f"저장: {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
