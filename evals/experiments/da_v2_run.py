"""예제 A의 V2 요건을 실제 모델로 여러 번 판정해 da_v2가 채점하는 형식으로 저장한다(#146).

실제 모델을 부른다. 저장소 루트의 .env에 모델 키와 LANGSMITH_API_KEY가 있어야 한다. 정답지는 읽지 않는다.

    python -m evals.experiments.da_v2_run --runs 8 --out evals/results/<파일>.json
    python -m evals.experiments.fit_metrics evals/results/<파일>.json

실패한 실행도 버리지 않고 failed에 남긴다.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path

from evals.experiments.da_v2 import EXAMPLES, POSTING, ROOT, load

_captured = threading.local()


def setup() -> None:
    """키를 읽고 추적을 켠다. 모델의 첫 답과 검토 답은 find_support가 돌려주지 않아 지나가는 값을 적어 둔다."""
    from backend.app.agents import fit_search
    from backend.app.agents.posting_extract import _load_env

    _load_env()
    if not os.environ.get("LANGSMITH_API_KEY"):
        sys.exit("LangSmith 추적 없이 실제 모델을 돌리지 않는다. .env에 LANGSMITH_API_KEY를 넣는다.")
    os.environ["LANGSMITH_TRACING"] = "true"
    checked, reviewer = fit_search.checked, fit_search._reviewer

    def keep_answer(answer, *rest, **kwargs):
        _captured.value["answer"] = answer
        return checked(answer, *rest, **kwargs)

    def keep_review(llm):
        review = reviewer(llm)

        def call(*given):
            result = review(*given)
            _captured.value["review"] = result
            return result
        return call

    fit_search.checked, fit_search._reviewer = keep_answer, keep_review


def recorded(name: str, work) -> dict:
    """work(captured)를 추적과 사용량 측정 안에서 돌린다. 한 실행이 실패해도 다른 실행의 결과를 잃지 않게 error로 남긴다."""
    from langsmith import trace

    from backend.app.llm.usage import metered

    _captured.value = {}
    started = time.perf_counter()
    with metered() as meter, trace(name) as root:
        try:
            result = work(_captured.value)
        except Exception as error:
            result = {"error": f"{type(error).__name__}: {error}"}
    print(f"{name} {root.trace_id} {result.get('error', '')}", file=sys.stderr)
    return {**result, "trace_id": str(root.trace_id), "seconds": round(time.perf_counter() - started, 1),
            "calls": [{"model": c.model_name, "input": c.input_tokens, "output": c.output_tokens,
                       "seconds": round(c.latency_ms / 1000, 1), "cost": c.estimated_cost} for c in meter.calls]}


def source() -> dict:
    from backend.app.agents import fit_search
    from backend.app.agents.posting_extract import DEFAULT_MODEL

    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()  # noqa: E731
    model = os.environ.get("OPENAI_MODEL", DEFAULT_MODEL)
    return {"code_commit": git("rev-parse", "HEAD"), "changed_files": git("status", "--short", "backend", "contracts").splitlines(),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "langsmith_project": os.environ.get("LANGSMITH_PROJECT"),
            "fit_search_model": fit_search.SONNET if fit_search._hybrid() else model, "review_model": model}


def given_quotes(answer) -> dict:
    """모델이 쓴 그대로의 인용. 원문과 대조하기 전이라 틀린 인용도 들어 있다."""
    return {i.requirement_id: [[q.evidence_id, q.text] for q in i.quotes] for i in answer.requirements}


def plain(value):
    """검토 답을 JSON으로 적을 수 있게 바꾼다. 옛 코드의 번호 집합과 새 코드의 Reviewed를 모두 받는다."""
    if is_dataclass(value):
        return plain(asdict(value))
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    return sorted(value) if isinstance(value, (set, frozenset)) else value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=8)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    setup()
    from backend.app.agents import fit_search
    from contracts import Evidence, Requirement

    requirements = load(EXAMPLES / "jobs/requirements.json")["postings"][POSTING]
    user = next(u for u in load(EXAMPLES / "portfolios/users.json")["users"] if u["user_id"] == "A")
    items = {e["evidence_id"]: Evidence.model_validate(e) for e in load(EXAMPLES / "portfolios/evidence.json")["items"]}
    mine = [items[i] for i in user["registered_evidence_ids"] if items[i].author_id in user["confirmed_author_ids"]]
    asked = [Requirement.model_validate(r) for r in requirements]

    def one(n: int) -> dict:
        def work(captured):
            supports = fit_search.find_support(asked, mine)
            given = captured["answer"].requirements
            return {"proposed": {i.requirement_id: i.status.value for i in given},
                    "tasks": {i.requirement_id: getattr(i, "tasks", []) for i in given},
                    "given": given_quotes(captured["answer"]), "review": plain(captured.get("review")),
                    "matches": [s.match.model_dump(mode="json") for s in supports],
                    "quotes": {s.match.requirement_id: [[q.evidence_id, q.text] for q in s.quotes] for s in supports}}
        result = recorded(f"da_v2_run {n}", work)
        return {"event": f"run-{n}", "user": "A", "fit_search_id": result["trace_id"], "step_fit_id": result["trace_id"], **result}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        runs = list(pool.map(one, range(1, args.runs + 1)))
    args.out.write_text(json.dumps({"source": source(), "posting": POSTING, "requirements": requirements,
                                    "runs": [r for r in runs if "error" not in r],
                                    "failed": [r for r in runs if "error" in r]},
                                   ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
