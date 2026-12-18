"""적합도 검증 평가: 검색 평가 v2 데이터셋으로 fit_search.find_support의 최종 판단을 잰다(#77).

사용자–공고 쌍마다 공고 요건 전체와 그 사용자의 본인 근거를 넘기고, 요건별 상태와 인용 근거를 정답과 비교한다.

정답(evals/datasets/retrieval_v2.py의 golds)
- 찾아야 하는 요건: strict 정답(skill과 블라인드 재라벨이 모두 인정한 근거)이 있다
- 찾으면 안 되는 요건: lenient 정답(어느 한쪽이라도 인정한 근거)이 없다
- 그 사이(한쪽만 인정)는 애매한 요건으로 따로 센다

지표
- 근거 없는 확인: 찾으면 안 되는 요건을 미확인이 아닌 상태(확인됨·일부·본인 진술)로 판단한 비율. 0에 가까워야 한다
- 함정 인용: 함정 문서(낱말만 겹치고 증명하지 못하는 근거)를 인용한 요건 수
- 정답 밖 인용: 인용한 근거 중 lenient 정답에 없는 근거의 비율
- 놓침: 찾아야 하는 요건을 미확인으로 판단한 비율
- 상태 분포. 가상 사용자 근거는 대부분 본인 기록(til)이라 찾으면 본인 진술(self_reported)이 된다

실제 모델을 부른다. .env에 OPENAI_API_KEY가 있어야 하고, LangSmith 추적을 켠 뒤 돌린다.

    python -m evals.experiments.fit_eval [--pairs 30] [--workers 4] [--out evals/results/....json]
"""
import argparse
import json
import os
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

UNVERIFIED = "unverified"


def select_pairs(users, postings, labels, relevance) -> list[tuple]:
    """사용자마다 관련도 2·1·0 공고 하나씩. 관련도 1이 없으면 관련도 2를 하나 더 고른다.

    관련도 0은 재라벨이 있는 쌍(인접·융합 공고)에서 고른다. 그래야 찾으면 안 되는 요건의 정답이 확실하다.
    """
    relabeled = {(u, p) for u, p, _ in labels}
    pairs = []
    for user in users:
        by_grade = {g: [p for p in postings if relevance(user, p) == g] for g in (0, 1, 2)}
        strong = by_grade[2][:2] if not by_grade[1] else by_grade[2][:1]
        partial = [p for p in by_grade[1] if p.role == "fusion"][:1] or by_grade[1][:1]
        zero = [p for p in by_grade[0] if (user.user_id, p.posting_id) in relabeled][:1]
        pairs += [(user, p) for p in strong + partial + zero]
    return pairs


def classify(gold: dict[str, list[str]]) -> str:
    if gold["strict"]:
        return "should_find"
    if not gold["lenient"]:
        return "should_not_find"
    return "ambiguous"


def score(rows: list[dict]) -> dict:
    """요건별 판단 행으로 지표를 낸다. 행: kind, status, cited, lenient, traps, grade, group, level."""
    def rate(selected, test):
        selected = list(selected)
        return {"rate": round(sum(map(test, selected)) / len(selected), 4) if selected else None, "n": len(selected)}

    should_not = [r for r in rows if r["kind"] == "should_not_find"]
    should = [r for r in rows if r["kind"] == "should_find"]
    cited = [(r, e) for r in rows for e in r["cited"]]
    result = {
        "requirements": len(rows),
        "kinds": dict(Counter(r["kind"] for r in rows)),
        "unsupported_confirm": rate(should_not, lambda r: r["status"] != UNVERIFIED),
        "trap_cited_requirements": sum(bool(set(r["cited"]) & set(r["traps"])) for r in rows),
        "citations": len(cited),
        "citation_outside_gold": rate(cited, lambda pair: pair[1] not in pair[0]["lenient"]),
        "miss": rate(should, lambda r: r["status"] == UNVERIFIED),
        "status": dict(Counter(r["status"] for r in rows)),
    }
    for key in ("grade", "group", "level"):
        result[f"by_{key}"] = {str(v): {"unsupported_confirm": rate((r for r in should_not if r[key] == v),
                                                                     lambda r: r["status"] != UNVERIFIED),
                                        "miss": rate((r for r in should if r[key] == v),
                                                     lambda r: r["status"] == UNVERIFIED)}
                               for v in sorted({r[key] for r in rows}, key=str)}
    return result


def judge_pair(user, posting, labels, find_support) -> dict:
    """한 쌍을 판단해 요건별 행을 만든다. 실패하면 error를 남긴다."""
    from contracts import Requirement, RequirementLevel
    from evals.datasets import retrieval_v2 as data

    requirements = [Requirement(requirement_id=r.requirement_id, text=r.text, level=RequirementLevel(r.level))
                    for r in posting.requirements]
    started = time.perf_counter()
    try:
        supports = {s.match.requirement_id: s for s in find_support(requirements, user.evidence)}
        error = None
    except Exception as failure:  # 모델 실패도 결과로 남긴다
        supports, error = {}, f"{type(failure).__name__}: {failure}"
    rows = []
    for r in posting.requirements:
        gold = data.golds(user, posting, r, labels)
        support = supports.get(r.requirement_id)
        rows.append({"user": user.user_id, "group": user.group, "posting": posting.posting_id,
                     "grade": data.relevance(user, posting), "requirement_id": r.requirement_id, "level": r.level,
                     "text": r.text, "kind": classify(gold), "strict": gold["strict"], "lenient": gold["lenient"],
                     "traps": sorted(user.traps),
                     "status": support.match.status.value if support else None,
                     "cited": list(support.match.evidence_ids) if support else [],
                     "quotes": [[q.evidence_id, q.text] for q in support.quotes] if support else [],
                     "note": support.match.note if support else ""})
    return {"user": user.user_id, "posting": posting.posting_id, "seconds": round(time.perf_counter() - started, 1),
            "error": error, "rows": rows}


def run(find_support, pairs_limit: int | None, workers: int) -> dict:
    from evals.datasets import retrieval_v2 as data

    users, postings, labels = data.users(), data.postings(), data.relabels()
    pairs = select_pairs(users, postings, labels, data.relevance)[:pairs_limit]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(judge_pair, u, p, labels, find_support) for u, p in pairs]
        results = []
        for n, future in enumerate(futures, 1):
            results.append(future.result())
            done = results[-1]
            print(f"{n}/{len(futures)} {done['user']} {done['posting']} {done['seconds']}초"
                  f"{' 실패: ' + done['error'] if done['error'] else ''}", file=sys.stderr)
    rows = [r for result in results if not result["error"] for r in result["rows"]]
    return {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "provider": os.environ.get("LLM_PROVIDER", "").strip().lower() or "openai",
            "model": os.environ.get("OPENAI_MODEL"), "pairs": [[u.user_id, p.posting_id] for u, p in pairs],
            "failed_pairs": [[r["user"], r["posting"], r["error"]] for r in results if r["error"]],
            "summary": score(rows), "details": results}


def report(result: dict) -> str:
    s = result["summary"]

    def pct(block):
        return f"{block['rate']:.1%} ({block['n']}개 중)" if block["rate"] is not None else "-"

    lines = [f"공급자 {result['provider']}, OpenAI 모델 {result['model'] or '기본값(gpt-6-luna)'}, 쌍 {len(result['pairs'])}개(실패 {len(result['failed_pairs'])}), "
             f"요건 {s['requirements']}개 {s['kinds']}",
             f"근거 없는 확인: {pct(s['unsupported_confirm'])}",
             f"함정 문서를 인용한 요건: {s['trap_cited_requirements']}개",
             f"정답 밖 인용: {pct(s['citation_outside_gold'])}",
             f"놓침: {pct(s['miss'])}",
             f"상태 분포: {s['status']}"]
    for key, title in (("by_grade", "관련도별"), ("by_group", "직군 계열별"), ("by_level", "요건 종류별")):
        lines.append(f"{title}: " + ", ".join(f"{k} 근거 없는 확인 {pct(v['unsupported_confirm'])} / 놓침 {pct(v['miss'])}"
                                              for k, v in s[key].items()))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pairs", type=int, help="앞에서부터 이만큼만(사용자 순서). 기본은 전체 30쌍")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, help="결과 JSON을 남길 경로")
    args = parser.parse_args()
    from backend.app.agents.fit_search import find_support
    from backend.app.agents.posting_extract import _load_env

    _load_env()
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit(".env나 환경변수에 OPENAI_API_KEY가 필요하다.")
    result = run(find_support, args.pairs, args.workers)
    print(report(result))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n저장: {args.out}")


if __name__ == "__main__":
    main()
