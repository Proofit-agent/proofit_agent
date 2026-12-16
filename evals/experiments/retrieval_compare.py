"""벡터 검색과 벡터+BM25 검색의 정확도를 예제 정답지로 비교한다(기획서 8절 비교 실험).

- 문서: 예제 사용자 A가 본인 작성으로 확인한 근거
- 질문: 공고 요건 문장. 정답지(requirement_map_for_A)에 정답 근거가 있는 요건만 센다
- 지표: 상위 3개 근거 안에 정답 근거가 하나라도 나온 비율. 같은 근거의 조각은 하나로 센다
- 같은 질문을 방식마다 RUNS번 돌린다. 실행마다 임베딩을 새로 받는다
- 참고로 임베딩 없는 BM25도 함께 보여 준다
- --projects를 주면 커밋 임베딩에만 저장소 설명(evals/datasets/projects.json)을 붙인다(#73). BM25는 그대로다

.env에 OPENAI_API_KEY가 있어야 한다. 제출용 결과는 한 계정으로 돌려 --out evals/results/...json으로 남긴다.

    python -m evals.experiments.retrieval_compare [--projects] [--out 경로]
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from backend.app.agents.fake import EXAMPLES, _evidence, _load, _user
from backend.app.agents.posting_extract import _load_env
from backend.app.retrieval.index import DEFAULT_EMBEDDING_MODEL, CachedEmbeddings, Index

POSTINGS = ["edu-ai-service-v1.md", "learning-agent-junior-v2.md"]  # 정답지에 요건별 정답이 있는 공고
TOP = 3
RUNS = 3
MODES = ("vector", "hybrid", "bm25")


def cases() -> list[dict]:
    expected = json.loads((EXAMPLES / "expected" / "expected.json").read_text(encoding="utf-8"))
    requirements = _load("jobs/requirements.json")["postings"]
    found = []
    for name in POSTINGS:
        gold = {r["requirement_id"]: r["evidence_ids"] for r in expected["requirement_map_for_A"][name]}
        for requirement in requirements[name]:
            if gold.get(requirement["requirement_id"]):
                found.append({"posting": name, "requirement_id": requirement["requirement_id"],
                              "query": requirement["text"], "gold": gold[requirement["requirement_id"]]})
    return found


def top_ids(index: Index, query: str, mode: str) -> list[str]:
    """중복을 뺀 상위 근거 ID. 조각을 넉넉히 받아 근거 TOP개를 채운다."""
    ids = []
    for hit in index.search(query, k=50, mode=mode):
        if hit.chunk.evidence_id not in ids:
            ids.append(hit.chunk.evidence_id)
    return ids[:TOP]


def run(embeddings_factory, projects: dict[str, str] | None = None) -> dict:
    user, items = _user("A"), _evidence()
    mine = [items[i] for i in user["registered_evidence_ids"] if items[i].author_id in user["confirmed_author_ids"]]
    asked = cases()
    runs = {mode: [] for mode in MODES}
    for n in range(RUNS):
        started = time.perf_counter()
        index = Index(CachedEmbeddings(embeddings_factory()))
        index.add(mine, projects=projects)
        for mode in MODES:
            results = []
            for case in asked:
                ids = top_ids(index, case["query"], mode)
                results.append({**case, "top": ids, "hit": bool(set(ids) & set(case["gold"]))})
            runs[mode].append({"run": n + 1, "hits": sum(r["hit"] for r in results), "results": results})
        print(f"실행 {n + 1}/{RUNS} 끝 ({time.perf_counter() - started:.1f}초)", file=sys.stderr)
    summary = {mode: {"hit_rate": sum(r["hits"] for r in rs) / (len(asked) * RUNS),
                      "hits_per_run": [r["hits"] for r in rs]} for mode, rs in runs.items()}
    return {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "embedding_model": os.environ.get("OPENAI_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
            "projects": projects or {}, "documents": [e.evidence_id for e in mine], "cases": len(asked), "runs": RUNS, "top": TOP,
            "summary": summary, "details": runs}


def report(result: dict) -> str:
    lines = [f"임베딩: {result['embedding_model']}, 문서 {len(result['documents'])}개, "
             f"정답 근거가 있는 질문 {result['cases']}개 × {result['runs']}회, 상위 {result['top']}개"]
    for mode, s in result["summary"].items():
        lines.append(f"  {mode:7} {s['hit_rate']:.1%}  (실행별 적중 {s['hits_per_run']})")
    for mode, rs in result["details"].items():
        missed = [f"{r['posting']}:{r['requirement_id']} 정답 {r['gold']} 상위 {r['top']}"
                  for r in rs[0]["results"] if not r["hit"]]
        if missed:
            lines.append(f"\n{mode} 첫 실행에서 놓친 질문:")
            lines += [f"  {m}" for m in missed]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="결과 JSON을 남길 경로")
    parser.add_argument("--projects", action="store_true", help="커밋 임베딩에 저장소 설명을 붙인다")
    args = parser.parse_args()
    projects = None
    if args.projects:
        found = json.loads((Path(__file__).resolve().parents[1] / "datasets" / "projects.json").read_text(encoding="utf-8"))
        projects = {repo: text for repo, text in found["projects"].items() if text}
    _load_env()
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit(".env나 환경변수에 OPENAI_API_KEY가 필요하다.")
    from langchain_openai import OpenAIEmbeddings

    result = run(lambda: OpenAIEmbeddings(model=os.environ.get("OPENAI_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)),
                 projects)
    print(report(result))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n저장: {args.out}")


if __name__ == "__main__":
    main()
