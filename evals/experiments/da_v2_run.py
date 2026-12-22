"""예제 A의 V2 요건을 실제 모델로 여러 번 판정해 da_v2가 채점하는 형식으로 저장한다(#146).

실제 모델을 부른다. 저장소 루트의 .env에 모델 키와 LANGSMITH_API_KEY가 있어야 한다. 정답지는 읽지 않는다.

    python -m evals.experiments.da_v2_run --runs 8 --out evals/results/<파일>.json
    python -m evals.experiments.da_v2 --input evals/results/<파일>.json
"""
import argparse
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from evals.experiments.da_v2 import EXAMPLES, POSTING, ROOT, load


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=8)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    from backend.app.agents import fit_search
    from backend.app.agents.posting_extract import DEFAULT_MODEL, _load_env
    from contracts import Evidence, Requirement

    _load_env()
    if not os.environ.get("LANGSMITH_API_KEY"):
        sys.exit("LangSmith 추적 없이 실제 모델을 돌리지 않는다. .env에 LANGSMITH_API_KEY를 넣는다.")
    os.environ["LANGSMITH_TRACING"] = "true"
    from langsmith import trace

    requirements = load(EXAMPLES / "jobs/requirements.json")["postings"][POSTING]
    user = next(u for u in load(EXAMPLES / "portfolios/users.json")["users"] if u["user_id"] == "A")
    items = {e["evidence_id"]: Evidence.model_validate(e) for e in load(EXAMPLES / "portfolios/evidence.json")["items"]}
    mine = [items[i] for i in user["registered_evidence_ids"] if items[i].author_id in user["confirmed_author_ids"]]
    asked = [Requirement.model_validate(r) for r in requirements]

    # 후처리 전 모델의 답(proposed)은 find_support가 돌려주지 않아 checked에 들어가는 값을 적어 둔다
    answers, original = threading.local(), fit_search.checked

    def checked(answer, *rest, **kwargs):
        answers.last = answer
        return original(answer, *rest, **kwargs)

    fit_search.checked = checked

    def one(n: int) -> dict:
        with trace(f"da_v2_run {n}") as root:
            supports = fit_search.find_support(asked, mine)
        given = answers.last.requirements
        print(f"{n}/{args.runs} {root.trace_id}", file=sys.stderr)
        return {"event": f"run-{n}", "trace_id": str(root.trace_id), "user": "A",
                "fit_search_id": str(root.id), "step_fit_id": str(root.id),
                "proposed": {i.requirement_id: i.status.value for i in given},
                "parts": {i.requirement_id: [p.model_dump() for p in getattr(i, "parts", [])] for i in given},
                "matches": [s.match.model_dump(mode="json") for s in supports],
                "quotes": {s.match.requirement_id: [[q.evidence_id, q.text] for q in s.quotes] for s in supports}}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        runs = list(pool.map(one, range(1, args.runs + 1)))
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True)
    source = {"code_commit": commit.stdout.strip(), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "langsmith_project": os.environ.get("LANGSMITH_PROJECT"),
              "fit_search_model": fit_search.SONNET if fit_search._hybrid() else os.environ.get("OPENAI_MODEL", DEFAULT_MODEL),
              "review_model": os.environ.get("OPENAI_MODEL", DEFAULT_MODEL)}
    args.out.write_text(json.dumps({"source": source, "posting": POSTING, "requirements": requirements, "runs": runs},
                                   ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
