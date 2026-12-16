"""저장소 설명을 커밋 임베딩에만 붙였을 때 검색 평가 v2가 어떻게 바뀌는지 본다(#73).

- 기준(base): 검색 평가 v2(evals/experiments/retrieval_v2.py)의 run_once 그대로
- 설명(project): 커밋 근거의 임베딩용 글에만 `[프로젝트: 설명]`을 붙인다. BM25는 두 쪽 모두 원래 글이다
  - 근거 찾기: 사용자 색인에 근거를 넣을 때 Index.add(..., projects)
  - 공고 찾기: 근거가 질문이므로 벡터 쪽 질문(vector_query)에만 설명을 붙이고 BM25는 원래 글로 찾는다
- 설명은 evals/datasets/projects.json(GitHub.describe()로 받은 값). 저장소 주소가 있는 커밋은 U01(예제 사용자 A)뿐이라
  U02~U10은 두 쪽의 글이 같다. 같은 실행 안에서 두 쪽이 같은 임베딩 캐시를 쓰므로 U02~U10 점수는 똑같아야 한다
- 결과에는 두 쪽의 전체 요약(retrieval_v2.summarize)과 사용자별 짝 비교를 함께 남긴다

#72(검색 평가 v2)의 데이터셋과 스크립트가 있어야 돈다. .env에 OPENAI_API_KEY가 있어야 한다.

    python -m evals.experiments.retrieval_project [--runs 3] [--out evals/results/....json] [--bm25-only]
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

from backend.app.retrieval.index import DEFAULT_EMBEDDING_MODEL, RRF_K, Index, project_of, with_project
from evals.datasets import retrieval_v2 as data
from evals.experiments import retrieval_v2 as v2

PROJECTS = Path(__file__).resolve().parents[1] / "datasets" / "projects.json"
ARMS = ("base", "project")


def projects() -> dict[str, str]:
    found = json.loads(PROJECTS.read_text(encoding="utf-8"))["projects"]
    return {repo.casefold(): text for repo, text in found.items() if text}


def state_pairs(user: data.User, state: str, described: dict[str, str]) -> list[tuple[str, str]]:
    """(BM25 질문, 벡터 질문). 프로필 한 줄은 커밋이 아니라 설명을 붙이지 않는다."""
    pairs = [(v2._query_text(e), with_project(v2._query_text(e), described.get(project_of(e) or "")))
             for e in user.evidence]
    return {"full": pairs, "half": pairs[::2], "profile": [(user.profile, user.profile)]}[state]


def rank_postings(index: Index, pairs: list[tuple[str, str]], mode: str, posting_ids: list[str]) -> list[str]:
    """retrieval_v2.rank_postings와 같고, 벡터 쪽만 vector_query로 찾는다."""
    scores: dict[str, float] = defaultdict(float)
    for query, vector_query in pairs:
        seen = []
        for hit in index.search(query, k=len(posting_ids) * 3, mode=mode, vector_query=vector_query):
            if hit.chunk.evidence_id not in seen:
                seen.append(hit.chunk.evidence_id)
        for rank, posting_id in enumerate(seen, 1):
            scores[posting_id] += 1 / (RRF_K + rank)
    return sorted(posting_ids, key=lambda p: (-scores.get(p, 0.0), p))


def run_project(embeddings, modes, users, postings, cases, grades, described) -> dict:
    """retrieval_v2.run_once와 같은 모양. 설명을 임베딩 쪽에만 넣는다."""
    posting_ids = [p.posting_id for p in postings]
    if isinstance(embeddings, v2.QueryEmbeddings):
        embeddings.prefetch([q for u in users for s in v2.STATES for pair in state_pairs(u, s, described) for q in pair]
                            + [c["query"] for c in cases])
    board = Index(embeddings)
    board.add([p.as_evidence() for p in postings])
    find = {}
    for mode in modes:
        rows = []
        for user in users:
            for state in v2.STATES:
                ranking = rank_postings(board, state_pairs(user, state, described), mode, posting_ids)
                for basis in v2.BASES:
                    grade = grades[basis][user.user_id]
                    fusion = [p.posting_id for p in postings if p.role == "fusion" and grade[p.posting_id]]
                    rows.append({"user": user.user_id, "group": user.group, "state": state, "basis": basis,
                                 **v2.posting_metrics(ranking, grade, fusion)})
        find[mode] = rows
    indexes = {}
    for user in users:
        indexes[user.user_id] = Index(embeddings)
        indexes[user.user_id].add(user.evidence, projects=described)
    traps = {u.user_id: set(u.traps) for u in users}
    evidence = {}
    for mode in modes:
        rows = []
        for case in cases:
            top = v2.top_evidence(indexes[case["user"]], case["query"], mode)
            row = {"top": top[:v2.TOP], "trap3": float(bool(set(top[:v2.TOP]) & traps[case["user"]]))}
            for name, gold in case["gold"].items():
                row[name] = v2.evidence_metrics(top, gold, traps[case["user"]]) if gold else None
            rows.append(row)
        evidence[mode] = rows
    return {"postings": find, "evidence": evidence}


def by_user(runs: dict[str, list[dict]], modes, cases) -> dict:
    """사용자별 두 쪽의 값과 차이(project - base). 공고 찾기는 nDCG@10(기준·상태별), 근거 찾기는 Hit@3·MRR@10(strict)."""
    table: dict = {"postings": {}, "evidence": {}}
    for mode in modes:
        for basis in v2.BASES:
            for state in v2.STATES:
                key = f"{mode}|{basis}|{state}"
                values = {arm: defaultdict(list) for arm in ARMS}
                for arm in ARMS:
                    for run_ in runs[arm]:
                        for r in run_["postings"][mode]:
                            if r["basis"] == basis and r["state"] == state:
                                values[arm][r["user"]].append(r["ndcg10"])
                table["postings"][key] = {
                    u: {"base": round(mean(values["base"][u]), 4), "project": round(mean(values["project"][u]), 4),
                        "diff": round(mean(values["project"][u]) - mean(values["base"][u]), 4)}
                    for u in values["base"]}
        gold = [n for n, c in enumerate(cases) if c["gold"]["strict"]]
        for metric in ("hit3", "rr10"):
            key = f"{mode}|strict|{metric}"
            table["evidence"][key] = {}
            for user in dict.fromkeys(cases[n]["user"] for n in gold):
                picked = [n for n in gold if cases[n]["user"] == user]
                arm_mean = {arm: mean(run_["evidence"][mode][n]["strict"][metric] for run_ in runs[arm] for n in picked)
                            for arm in ARMS}
                table["evidence"][key][user] = {"base": round(arm_mean["base"], 4),
                                                "project": round(arm_mean["project"], 4),
                                                "diff": round(arm_mean["project"] - arm_mean["base"], 4),
                                                "cases": len(picked)}
    return table


def checks(table: dict) -> dict:
    """완료 기준: U01 hybrid 공고 찾기가 오르고, 다른 사용자의 어떤 값도 떨어지지 않는다."""
    others = [v["diff"] for block in table.values() for rows in block.values()
              for user, v in rows.items() if user != "U01"]
    hybrid = {k: v["U01"]["diff"] for k, v in table["postings"].items() if k.startswith("hybrid|") and "U01" in v}
    return {"u01_hybrid_ndcg10_diff": hybrid,
            "others_min_diff": min(others) if others else None,
            "others_max_abs_diff": max(map(abs, others)) if others else None}


def run(embeddings_factory, runs: int) -> dict:
    users, postings, labels = data.users(), data.postings(), data.relabels()
    cases = v2.evidence_cases(users, postings, labels)
    grades = v2.grade_tables(users, postings, labels)
    described = projects()
    modes = ("vector", "bm25", "hybrid") if embeddings_factory else ("bm25",)
    results = {arm: [] for arm in ARMS}
    for n in range(runs):
        started = time.perf_counter()
        embeddings = v2.QueryEmbeddings(embeddings_factory()) if embeddings_factory else None
        results["base"].append(v2.run_once(embeddings, modes, users, postings, cases, grades))
        results["project"].append(run_project(embeddings, modes, users, postings, cases, grades, described))
        print(f"실행 {n + 1}/{runs} 끝 ({time.perf_counter() - started:.1f}초)", file=sys.stderr)
    table = by_user(results, modes, cases)
    return {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "embedding_model": os.environ.get("OPENAI_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL) if embeddings_factory else None,
            "runs": runs, "modes": list(modes), "projects": described,
            "described_users": sorted({u.user_id for u in users if any(project_of(e) in described for e in u.evidence)}),
            "checks": checks(table), "by_user": table,
            "summary": {arm: v2.summarize(results[arm], modes, cases) for arm in ARMS}}


def report(result: dict) -> str:
    c, t = result["checks"], result["by_user"]
    lines = [f"임베딩 {result['embedding_model']}, 실행 {result['runs']}회, 설명이 붙은 사용자 {result['described_users']}",
             "\nU01 공고 찾기 nDCG@10 (기준 → 설명, 차이)"]
    for key, rows in t["postings"].items():
        if "U01" in rows:
            v = rows["U01"]
            lines.append(f"  {key:28} {v['base']:.3f} → {v['project']:.3f} ({v['diff']:+.3f})")
    lines.append("\nU01 근거 찾기 (strict)")
    for key, rows in t["evidence"].items():
        if "U01" in rows:
            v = rows["U01"]
            lines.append(f"  {key:28} {v['base']:.3f} → {v['project']:.3f} ({v['diff']:+.3f}), {v['cases']}문항")
    lines.append(f"\nU02~U10 모든 값의 차이: 최소 {c['others_min_diff']}, 절댓값 최대 {c['others_max_abs_diff']}")
    for arm in ARMS:
        o = result["summary"][arm]["postings"]["skill"]
        lines.append(f"[{arm}] 전체 공고 찾기 nDCG@10(skill): "
                     + ", ".join(f"{m} {o[m]['overall']['ndcg10']:.3f}" for m in result["modes"]))
        e = result["summary"][arm]["evidence"]["strict"]
        lines.append(f"[{arm}] 전체 근거 찾기 Hit@3(strict): "
                     + ", ".join(f"{m} {e[m]['overall']['hit3']:.3f}" for m in result["modes"]))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out", type=Path, help="결과 JSON을 남길 경로")
    parser.add_argument("--bm25-only", action="store_true", help="임베딩 없이 BM25만. 두 쪽이 같아야 한다")
    args = parser.parse_args()
    factory = None
    if not args.bm25_only:
        from backend.app.agents.posting_extract import _load_env

        _load_env()
        if not os.environ.get("OPENAI_API_KEY"):
            sys.exit(".env나 환경변수에 OPENAI_API_KEY가 필요하다. 임베딩 없이 돌리려면 --bm25-only")
        from langchain_openai import OpenAIEmbeddings

        model = os.environ.get("OPENAI_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
        factory = lambda: OpenAIEmbeddings(model=model)  # noqa: E731
    result = run(factory, args.runs)
    print(report(result))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        print(f"\n저장: {args.out}")


if __name__ == "__main__":
    main()
