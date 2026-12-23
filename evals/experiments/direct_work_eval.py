"""V2가 아닌 6개 직군의 합성 공고로, 직접 한 일과 준비·보조를 구분하는지 잰다(#146).

실제 모델을 부른다. .env에 모델 키와 LANGSMITH_API_KEY가 있어야 한다. 정답은 채점에서만 쓴다.

    python -m evals.experiments.direct_work_eval --mode review --runs 3 --out evals/results/<파일>.json
    python -m evals.experiments.direct_work_eval --mode full --runs 1 --out evals/results/<파일>.json
    python -m evals.experiments.fit_metrics evals/results/<파일>.json

- review: 근거 찾기가 모든 요건을 confirmed라고 답했다고 두고 인용 검토와 그 뒤 코드만 잰다. 검토 모델만 부른다.
  작업 분해도 정답을 넘기므로 근거 찾기와 분해의 정확도는 알 수 없다. 작업을 쓰지 않는 옛 코드와 비교하면 그만큼 유리하다.
- full: 공고마다 근거 찾기부터 끝까지 돌린다. 맞섬 사례(edge_cases)는 넣지 않는다.
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from evals.experiments.da_v2 import ROOT, load

DATASET = ROOT / "evals/datasets/direct_work.json"
BATCH = 12  # 한 번에 검토할 요건 수. 실제 공고 하나의 요건 수와 비슷하게 둔다


def cases(data: dict) -> list[dict]:
    """요건 하나씩 {id, text, level, tasks, evidence, expected, missing}으로 편다."""
    postings = {p["id"]: {r["id"]: r for r in p["requirements"]} for p in data["postings"]}
    result = [{**postings[p["posting"]][key], "id": f"{p['id']}/{key}", "evidence": p["evidence"], "expected": gold,
               "missing": False} for p in data["profiles"] for key, gold in p["expected"].items()]
    return result + [{"id": e["id"], "level": "required", "text": e["requirement"], "tasks": e["tasks"],
                      "evidence": e["evidence"], "expected": e["expected"], "missing": e["missing"]}
                     for e in data["edge_cases"]]


def labelled(case: dict) -> list[dict]:
    """정답이 있는 줄. 인용할 줄(lines)과, 인용하지 않아도 검토가 함께 보는 커밋 첫 줄(firsts)이다."""
    return case["expected"]["lines"] + case["expected"].get("firsts", [])


def evidence_of(rows: list[dict]) -> list:
    from contracts import Evidence
    return [Evidence(evidence_id=e["id"], version="1", kind=e["kind"], author_id="me", title=e["excerpt"].splitlines()[0],
                     excerpt=e["excerpt"], location="합성 자료") for e in {e["id"]: e for e in rows}.values()]


def judge(batch: list[dict], review) -> tuple[list[dict], dict]:
    """정답 인용을 confirmed로 넘겨 검토와 최종 판정을 돌린다. review는 fit_search._reviewer가 만든 함수다."""
    from backend.app.agents.fit_search import _Answer, checked
    from contracts import Requirement

    evidence = {e.evidence_id: e for e in evidence_of([e for c in batch for e in c["evidence"]])}
    quoted = lambda q: evidence[q["evidence"]].excerpt.splitlines()[q["line"]]  # noqa: E731
    answer = _Answer.model_validate({"requirements": [
        {"requirement_id": c["id"], "status": "confirmed", "tasks": c["tasks"], "note": "",
         "quotes": [{"evidence_id": q["evidence"], "text": quoted(q)} for q in c["expected"]["lines"]]} for c in batch]})
    asked = [Requirement(requirement_id=c["id"], text=c["text"], level=c["level"]) for c in batch]
    supports = checked(answer, asked, list(evidence.values()), review=review)
    return ([{"id": c["id"], "expected": c["expected"]["status"], "final": s.match.status.value}
             for c, s in zip(batch, supports, strict=True)],
            {s.match.requirement_id: [[q.evidence_id, q.text] for q in s.quotes] for s in supports})


def grade_rows(batch: list[dict], lines: list, reviewed) -> list[dict]:
    """줄과 작업마다 검토 모델의 판단이 정답과 같은지. 줄별 판단을 돌려주지 않는 옛 코드에서는 빈 목록이다."""
    if not hasattr(reviewed, "grades"):
        return []
    gold = {(c["id"], q["evidence"], next(e for e in c["evidence"] if e["id"] == q["evidence"])["excerpt"]
             .splitlines()[q["line"]]): q["levels"] for c in batch for q in labelled(c)}
    rows = []
    for n, line in enumerate(lines):
        case = batch[line.requirement]
        levels = gold.get((case["id"], line.source.evidence_id, line.text))
        for task in range(len(case["tasks"])) if levels is not None else ():
            grade = reviewed.grades[n]
            got = next((k for k in ("contradicted", "others", "direct", "supporting") if task in getattr(grade, k)), "unrelated")
            want = levels.get(str(task))
            # 정답을 적지 않은 작업(expected null)은 맞힌 것으로 세지 않는다. 직접으로 본 경우만 따로 센다
            rows.append({"id": case["id"], "evidence": line.source.evidence_id, "task": task, "expected": want, "got": got,
                         "right": got in want.split("|") if want else None})
    return rows


def main() -> None:
    from evals.experiments.da_v2_run import recorded, setup, source

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=("review", "full"), required=True)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    setup()
    from backend.app.agents import fit_search
    from backend.app.agents.posting_extract import default_llm
    from contracts import Requirement

    data = load(DATASET)
    every = cases(data)
    if args.mode == "review":
        units = [every[n::-(-len(every) // BATCH)] for n in range(-(-len(every) // BATCH))]  # 직군이 섞이게 나눈다
    else:
        units = [[c for c in every if c["id"].startswith(p["id"] + "/")] for p in data["profiles"]]

    def one(job) -> dict:
        run, batch = job

        def work(captured):
            if args.mode == "review":
                inner = fit_search._reviewer(default_llm())

                def review(*given):
                    result = inner(*given)
                    captured["grades"] = grade_rows(batch, given[-1], result)
                    return result
                rows, quotes = judge(batch, review)
                return {"rows": rows, "quotes": quotes, "grades": captured.get("grades", [])}
            # 자료의 ID에는 built·helped처럼 정답을 짐작할 말이 있다. 모델에는 뜻 없는 번호만 보인다
            real = {f"e{n}": e["id"] for n, e in enumerate(batch[0]["evidence"])}
            asked = [Requirement(requirement_id=f"r{n}", text=c["text"], level=c["level"]) for n, c in enumerate(batch)]
            shown = evidence_of([{**e, "id": key} for key, e in zip(real, batch[0]["evidence"], strict=True)])
            supports = [replace(s, match=s.match.model_copy(update={"requirement_id": c["id"]}),
                                quotes=[replace(q, evidence_id=real[q.evidence_id]) for q in s.quotes])
                        for c, s in zip(batch, fit_search.find_support(asked, shown), strict=True)]
            answers = {batch[int(i.requirement_id[1:])]["id"]: i for i in captured["answer"].requirements}
            proposed = {key: i.status.value for key, i in answers.items()}
            return {"given": {key: [[real.get(q.evidence_id, q.evidence_id), q.text] for q in i.quotes] for key, i in answers.items()},
                    "tasks": {key: getattr(i, "tasks", []) for key, i in answers.items()},
                    "rows": [{"id": c["id"], "expected": c["expected"]["status"], "proposed": proposed.get(c["id"]),
                              "final": s.match.status.value} for c, s in zip(batch, supports, strict=True)],
                    "quotes": {s.match.requirement_id: [[q.evidence_id, q.text] for q in s.quotes] for s in supports}}

        result = recorded(f"direct_work_{args.mode} {run} {batch[0]['id']}", work)
        if "error" in result:
            result["rows"] = [{"id": c["id"], "expected": c["expected"]["status"], "final": None} for c in batch]
        return result

    jobs = [(run, batch) for run in range(1, args.runs + 1) for batch in units]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        done = list(pool.map(one, jobs))
    args.out.write_text(json.dumps({
        "source": source(), "mode": args.mode, "evidence": {e["id"]: e["excerpt"].splitlines() for c in every for e in c["evidence"]},
        "rows": [r for d in done for r in d.pop("rows")], "grades": [g for d in done for g in d.pop("grades", [])],
        "runs": [d for d in done if "error" not in d], "failed": [d for d in done if "error" in d]},
        ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"저장: {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
