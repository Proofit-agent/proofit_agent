"""검색 평가 v2: 사용자 10명(직군 모두 다름)·공고 50개로 vector, bm25, hybrid를 비교한다(#69).

평가 ① 공고 찾기: 사용자 근거로 공고 50개에 순위를 매긴다
- 근거 상태 3가지: 근거 전체(full), 근거 절반(half), 희망 직무 한 줄(profile)
- 근거마다 공고를 검색하고 순위를 RRF(1/(60+순위)의 합)로 합친다. 공고 하나는 요건 원문을 한 줄씩 넣은 문서다
- 지표: nDCG@10(관련도 2·1·0), Recall@5(관련도 2인 공고), 상위 10개 중 무관(0) 공고 비율, 융합 공고의 평균 순위

평가 ② 근거 찾기: 관련도 1 이상인 사용자–공고 쌍의 요건으로 그 사용자의 본인 근거를 찾는다
- 질문은 공고 원문(original)과 동의어로 바꾼 문장(paraphrase) 두 가지
- 지표: Hit@3, Recall@3(상위 3개에 든 정답 근거 수 / 정답 근거 수), MRR@10, 상위 3개 안의 함정 문서 비율
- hybrid와 다른 방식의 차이는 짝을 유지한 채 사용자 단위로 다시 뽑는 부트스트랩 95% 신뢰구간으로 본다.
  같은 사용자의 질문들은 서로 독립이 아니어서 질문 단위로 뽑으면 구간이 좁아진다. 사용자가 10명이라 구간이 넓다

정답 기준: 관련도는 skill 정답(skill)과 재라벨을 반영한 것(relabel) 두 가지로, 근거 정답은 skill·strict·lenient
세 가지로 각각 계산한다(evals/datasets/retrieval_v2.py).

실행마다 색인과 임베딩 캐시를 새로 만든다. .env에 OPENAI_API_KEY가 있어야 한다. --bm25-only는 임베딩 없이 돈다.

    python -m evals.experiments.retrieval_v2 [--runs 3] [--out evals/results/....json] [--bm25-only]
"""
import argparse
import json
import math
import os
import random
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

from backend.app.retrieval.index import DEFAULT_EMBEDDING_MODEL, RRF_K, CachedEmbeddings, Index
from evals.datasets import retrieval_v2 as data

TOP, DEPTH = 3, 10
STATES = ("full", "half", "profile")
BOOTSTRAP = 2000


class QueryEmbeddings:
    """질문 임베딩을 미리 한꺼번에 받아 둔다. 같은 실행 안에서 vector와 hybrid가 같은 값을 쓴다."""

    def __init__(self, embeddings) -> None:
        self._documents = CachedEmbeddings(embeddings)
        self._queries: dict[str, list[float]] = {}

    def prefetch(self, texts: list[str], batch: int = 256) -> None:
        missing = list(dict.fromkeys(t for t in texts if t not in self._queries))
        for start in range(0, len(missing), batch):
            part = missing[start:start + batch]
            self._queries.update(zip(part, self._documents.embed_documents(part)))

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._documents.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        if text not in self._queries:
            self._queries[text] = self._documents.embed_query(text)
        return self._queries[text]


def _query_text(evidence) -> str:
    return f"{evidence.title}\n{evidence.excerpt}"


def state_queries(user: data.User, state: str) -> list[str]:
    texts = [_query_text(e) for e in user.evidence]
    return {"full": texts, "half": texts[::2], "profile": [user.profile]}[state]


def rank_postings(index: Index, queries: list[str], mode: str, posting_ids: list[str]) -> list[str]:
    scores: dict[str, float] = defaultdict(float)
    for query in queries:
        seen = []
        for hit in index.search(query, k=len(posting_ids) * 3, mode=mode):
            if hit.chunk.evidence_id not in seen:
                seen.append(hit.chunk.evidence_id)
        for rank, posting_id in enumerate(seen, 1):
            scores[posting_id] += 1 / (RRF_K + rank)
    # 점수가 없는 공고(BM25에서 낱말이 하나도 겹치지 않은 공고)는 ID 순서로 뒤에 둔다
    return sorted(posting_ids, key=lambda p: (-scores.get(p, 0.0), p))


def ndcg(grades: list[int], ideal: list[int], k: int = DEPTH) -> float:
    def dcg(values):
        return sum((2 ** g - 1) / math.log2(n + 2) for n, g in enumerate(values[:k]))
    best = dcg(sorted(ideal, reverse=True))
    return dcg(grades) / best if best else 0.0


def posting_metrics(ranking: list[str], grade: dict[str, int], fusion: list[str]) -> dict:
    grades = [grade[p] for p in ranking]
    strong = [p for p, g in grade.items() if g == 2]
    return {"ndcg10": ndcg(grades, list(grade.values())),
            "recall5": len(set(ranking[:5]) & set(strong)) / min(5, len(strong)),
            "irrelevant10": sum(g == 0 for g in grades[:DEPTH]) / DEPTH,
            "fusion_rank": mean(ranking.index(p) + 1 for p in fusion) if fusion else None,
            "top10": ranking[:DEPTH]}


def top_evidence(index: Index, query: str, mode: str) -> list[str]:
    ids = []
    for hit in index.search(query, k=60, mode=mode):
        if hit.chunk.evidence_id not in ids:
            ids.append(hit.chunk.evidence_id)
    return ids[:DEPTH]


def evidence_metrics(top: list[str], gold: list[str], traps: set[str]) -> dict:
    found = [n for n, i in enumerate(top, 1) if i in gold]
    return {"hit3": float(bool(set(top[:TOP]) & set(gold))),
            "recall3": len(set(top[:TOP]) & set(gold)) / len(gold),
            "rr10": 1 / found[0] if found else 0.0,
            "trap3": float(bool(set(top[:TOP]) & traps))}


BASES = ("skill", "relabel")


def grade_tables(users, postings, labels) -> dict[str, dict[str, dict[str, int]]]:
    """기준(skill, relabel) → 사용자 → 공고 → 관련도."""
    return {basis: {u.user_id: {p.posting_id: data.relevance(u, p, labels if basis == "relabel" else None)
                                for p in postings} for u in users} for basis in BASES}


def evidence_cases(users: list[data.User], postings: list[data.Posting], labels: data.Relabels) -> list[dict]:
    """skill 관련도가 1 이상인 쌍의 요건. 정답은 세 가지(data.GOLDS)를 함께 둔다."""
    cases = []
    for user in users:
        for posting in postings:
            grade = data.relevance(user, posting)
            if not grade:
                continue
            for r in posting.requirements:
                gold = data.golds(user, posting, r, labels)
                for variant, query in (("original", r.text), ("paraphrase", r.paraphrase)):
                    cases.append({"user": user.user_id, "group": user.group, "posting": posting.posting_id,
                                  "grade": grade, "requirement_id": r.requirement_id, "level": r.level,
                                  "skill": r.skill, "variant": variant, "query": query, "gold": gold})
    return cases


def run_once(embeddings, modes, users, postings, cases, grades) -> dict:
    posting_ids = [p.posting_id for p in postings]
    if isinstance(embeddings, QueryEmbeddings):
        embeddings.prefetch([q for u in users for s in STATES for q in state_queries(u, s)]
                            + [c["query"] for c in cases])
    board = Index(embeddings)
    board.add([p.as_evidence() for p in postings])
    find = {}
    for mode in modes:
        rows = []
        for user in users:
            for state in STATES:
                ranking = rank_postings(board, state_queries(user, state), mode, posting_ids)
                for basis in BASES:
                    grade = grades[basis][user.user_id]
                    fusion = [p.posting_id for p in postings if p.role == "fusion" and grade[p.posting_id]]
                    rows.append({"user": user.user_id, "group": user.group, "state": state, "basis": basis,
                                 **posting_metrics(ranking, grade, fusion)})
        find[mode] = rows
    indexes = {}
    for user in users:
        indexes[user.user_id] = Index(embeddings)
        indexes[user.user_id].add(user.evidence)
    traps = {u.user_id: set(u.traps) for u in users}
    evidence = {}
    for mode in modes:
        rows = []
        for case in cases:
            top = top_evidence(indexes[case["user"]], case["query"], mode)
            row = {"top": top[:TOP], "trap3": float(bool(set(top[:TOP]) & traps[case["user"]]))}
            for name, gold in case["gold"].items():
                row[name] = evidence_metrics(top, gold, traps[case["user"]]) if gold else None
            rows.append(row)
        evidence[mode] = rows
    return {"postings": find, "evidence": evidence}


def _avg(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(mean(values), 4) if values else None


def bootstrap(diffs: list[float], users: list[str], seed: int = 69) -> list[float]:
    """사용자 단위 부트스트랩. 사용자를 복원 추출하고 뽑힌 사용자의 차이를 모두 모아 평균한다."""
    by_user: dict[str, list[float]] = defaultdict(list)
    for diff, user in zip(diffs, users):
        by_user[user].append(diff)
    groups = list(by_user.values())
    rng = random.Random(seed)
    means = sorted(mean(d for g in rng.choices(groups, k=len(groups)) for d in g) for _ in range(BOOTSTRAP))
    return [round(means[int(BOOTSTRAP * 0.025)], 4), round(means[int(BOOTSTRAP * 0.975) - 1], 4)]


def summarize(runs: list[dict], modes, cases) -> dict:
    """postings: 관련도 기준별, evidence: 정답 기준별, compare: hybrid와 다른 방식의 짝 비교."""
    summary = {"postings": {}, "evidence": {}, "compare": {}}
    for basis in BASES:
        summary["postings"][basis] = {}
        for mode in modes:
            rows = [r for run in runs for r in run["postings"][mode] if r["basis"] == basis]
            block = {"overall": {k: _avg(r[k] for r in rows)
                                 for k in ("ndcg10", "recall5", "irrelevant10", "fusion_rank")}}
            for key in ("state", "group", "user"):
                block[f"by_{key}"] = {v: {k: _avg(r[k] for r in rows if r[key] == v)
                                          for k in ("ndcg10", "recall5", "irrelevant10")}
                                      for v in dict.fromkeys(r[key] for r in rows)}
            summary["postings"][basis][mode] = block
        if "hybrid" in modes:
            for other in (m for m in modes if m != "hybrid"):
                pick = lambda mode: [r for r in zip(*(run["postings"][mode] for run in runs))  # noqa: E731
                                     if r[0]["basis"] == basis]
                pairs = list(zip(pick("hybrid"), pick(other)))
                diffs = [mean(x["ndcg10"] for x in a) - mean(x["ndcg10"] for x in b) for a, b in pairs]
                summary["compare"][f"[{basis}] hybrid-{other}:ndcg10"] = {
                    "mean": round(mean(diffs), 4), "ci95": bootstrap(diffs, [a[0]["user"] for a, _ in pairs])}
    for name in data.GOLDS:
        gold = [n for n, c in enumerate(cases) if c["gold"][name]]
        per_case = {mode: {n: {k: mean(run["evidence"][mode][n][name][k] for run in runs)
                              for k in ("hit3", "recall3", "rr10", "trap3")} for n in gold} for mode in modes}
        summary["evidence"][name] = {"cases": len(gold)}
        for mode in modes:
            values = per_case[mode]
            block = {"overall": {k: _avg(values[n][k] for n in gold) for k in ("hit3", "recall3", "rr10", "trap3")},
                     "hit3_per_run": [_avg(run["evidence"][mode][n][name]["hit3"] for n in gold) for run in runs]}
            for key in ("variant", "level", "group", "user", "grade"):
                block[f"by_{key}"] = {str(v): {k: _avg(values[n][k] for n in gold if cases[n][key] == v)
                                               for k in ("hit3", "recall3", "rr10")}
                                      for v in dict.fromkeys(cases[n][key] for n in gold)}
            summary["evidence"][name][mode] = block
        if "hybrid" in modes:
            for other in (m for m in modes if m != "hybrid"):
                for k in ("hit3", "rr10"):
                    diffs = [per_case["hybrid"][n][k] - per_case[other][n][k] for n in gold]
                    summary["compare"][f"[{name}] hybrid-{other}:{k}"] = {
                        "mean": round(mean(diffs), 4), "ci95": bootstrap(diffs, [cases[n]["user"] for n in gold])}
    nogold = [n for n, c in enumerate(cases) if not c["gold"]["lenient"]]
    summary["nogold_trap3"] = {mode: _avg(run["evidence"][mode][n]["trap3"] for run in runs for n in nogold)
                               for mode in modes}
    return summary


def run(embeddings_factory, runs: int) -> dict:
    users, postings, labels = data.users(), data.postings(), data.relabels()
    cases = evidence_cases(users, postings, labels)
    grades = grade_tables(users, postings, labels)
    modes = ("vector", "bm25", "hybrid") if embeddings_factory else ("bm25",)
    results = []
    for n in range(runs):
        started = time.perf_counter()
        embeddings = QueryEmbeddings(embeddings_factory()) if embeddings_factory else None
        results.append(run_once(embeddings, modes, users, postings, cases, grades))
        print(f"실행 {n + 1}/{runs} 끝 ({time.perf_counter() - started:.1f}초)", file=sys.stderr)
    return {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "embedding_model": os.environ.get("OPENAI_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL) if embeddings_factory else None,
            "dataset": {"users": len(users), "postings": len(postings),
                        "documents": sum(len(u.evidence) for u in users),
                        "requirements": sum(len(p.requirements) for p in postings),
                        "relevance": {basis: {g: sum(v == g for row in table.values() for v in row.values())
                                              for g in (0, 1, 2)} for basis, table in grades.items()},
                        "posting_queries": len(users) * len(STATES), "evidence_queries": len(cases),
                        "evidence_queries_with_gold": {g: sum(bool(c["gold"][g]) for c in cases) for g in data.GOLDS}},
            "runs": runs, "modes": list(modes), "summary": summarize(results, modes, cases),
            "relevance": grades, "cases": cases, "details": results}


def resummarize(result: dict) -> dict:
    """저장한 결과의 검색 순위로 지표를 다시 계산한다. 임베딩을 다시 부르지 않는다.

    MRR@10은 실행 때 계산한 값을 그대로 쓴다(저장한 순위는 상위 3개뿐이다).
    """
    cases, users = result["cases"], {u.user_id: u for u in data.users()}
    for run_ in result["details"]:
        for rows in run_["evidence"].values():
            for case, row in zip(cases, rows):
                for name, gold in case["gold"].items():
                    if gold:
                        fresh = evidence_metrics(row["top"], gold, set(users[case["user"]].traps))
                        row[name] = {**fresh, "rr10": row[name]["rr10"]}
    result["summary"] = summarize(result["details"], result["modes"], cases)
    result["resummarized_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return result


def report(result: dict) -> str:
    d, s = result["dataset"], result["summary"]
    lines = [f"임베딩 {result['embedding_model']}, 사용자 {d['users']}명, 공고 {d['postings']}개, 문서 {d['documents']}개, "
             f"실행 {result['runs']}회", f"관련도 분포 {d['relevance']}",
             f"\n① 공고 찾기 (질문 {d['posting_queries']}개)"]
    for basis, modes in s["postings"].items():
        lines.append(f"  [관련도 {basis}] {'방식':7} {'nDCG@10':>8} {'Recall@5':>9} {'무관@10':>8} {'융합순위':>8}")
        for mode, block in modes.items():
            o = block["overall"]
            lines.append(f"  {'':14}{mode:7} {o['ndcg10']:8.3f} {o['recall5']:9.3f} {o['irrelevant10']:8.3f} "
                         f"{o['fusion_rank']:8.1f}")
    for key, title in (("by_state", "근거 상태별 nDCG@10"), ("by_group", "직군 계열별 nDCG@10")):
        lines.append(f"  {title}(skill): " + " / ".join(
            f"{mode} " + ", ".join(f"{k} {v['ndcg10']:.2f}" for k, v in block[key].items())
            for mode, block in s["postings"]["skill"].items()))
    lines.append(f"\n② 근거 찾기 (질문 {d['evidence_queries']}개, 정답 있는 질문 {d['evidence_queries_with_gold']})")
    for name, block in s["evidence"].items():
        lines.append(f"  [정답 {name}, {block['cases']}개] {'방식':7} {'Hit@3':>7} {'Recall@3':>9} {'MRR@10':>7} "
                     f"{'함정@3':>7}  실행별 Hit@3")
        for mode in (m for m in block if m != "cases"):
            o = block[mode]["overall"]
            lines.append(f"  {'':22}{mode:7} {o['hit3']:7.3f} {o['recall3']:9.3f} {o['rr10']:7.3f} {o['trap3']:7.3f}  "
                         f"{block[mode]['hit3_per_run']}")
    strict = s["evidence"]["strict"]
    for key, title in (("by_variant", "질문 표현별 Hit@3"), ("by_group", "직군 계열별 Hit@3"),
                       ("by_level", "요건 종류별 Hit@3")):
        lines.append(f"  {title}(strict): " + " / ".join(
            f"{mode} " + ", ".join(f"{k} {v['hit3']:.2f}" for k, v in strict[mode][key].items())
            for mode in strict if mode != "cases"))
    lines.append(f"  정답 없는 질문에서 상위 3개에 함정 문서가 든 비율: {s['nogold_trap3']}")
    if s["compare"]:
        lines.append("\n짝 비교 (평균 차이, 95% 신뢰구간)")
        lines += [f"  {k}: {v['mean']:+.3f} [{v['ci95'][0]:+.3f}, {v['ci95'][1]:+.3f}]" for k, v in s["compare"].items()]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out", type=Path, help="결과 JSON을 남길 경로")
    parser.add_argument("--bm25-only", action="store_true", help="임베딩 없이 BM25만")
    parser.add_argument("--resummarize", type=Path, help="저장한 결과 JSON의 지표만 다시 계산해 덮어쓴다")
    args = parser.parse_args()
    if args.resummarize:
        result = resummarize(json.loads(args.resummarize.read_text(encoding="utf-8")))
        args.resummarize.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(report(result))
        return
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
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n저장: {args.out}")


if __name__ == "__main__":
    main()
