"""추천 이유 평가: 신규 공고 추천(recommendations.recommend)의 관련도·추천 이유·근거 없는 판단을 직군별로 잰다(#126).

검색 평가 v2(#69)의 사용자 10명(직군 모두 다름)마다 공고 50개 전체를 후보로 주고 실제 recommend를 돌린다.
후보 선별 모델과 적합도(reassessment.fit_agent)는 제품 코드 그대로이고, 선별 모델의 원래 답만 옆에서 기록한다.

가정: 데이터셋 사용자에게는 포트폴리오 문서가 없다. 희망 직무 한 줄과 근거 제목을 한 줄씩 적은 문서를 만들어 쓴다.
그래서 "포트폴리오 한 줄"은 희망 직무 줄(방향)이거나 근거 제목 줄(경험)이다.

지표
- 관련도: 추천한 공고의 관련도(skill 정답, 재라벨 정답). 무관(0) 추천 수, 관련도 2 공고 중 추천된 수
- 추천 이유
  - 선별 모델이 고른 요건이 그 사용자의 근거로 증명되는 요건인가(lenient 정답이 있는가)
  - 근거 제목 줄을 이유로 댔다면 그 근거가 고른 요건을 실제로 증명하는가(skill 정답)
  - 한 줄이나 요건 ID가 원문에 없어 코드가 버린 답 수
- 근거 없는 판단(후보의 적합도 결과, 요건마다)
  - 근거 없는 확인: lenient 정답이 없는데 확인됨·일부로 판단
  - 인용 없는 확인: 미확인이 아닌데 인용 근거가 없음
  - 근거 없는 수치: 판단 이유(note)에 있는데 인용한 원문에는 없는 숫자
  - 원문에 없는 인용: ACTION 인용문이 근거나 공고 원문에 없음
- 알림 대상(ACTION) 후보의 관련도
- 호출·토큰·추정 비용(backend/app/llm/usage.py)

실제 모델을 부른다. OpenAI 모드로 돌린다(LLM_PROVIDER=openai).

    python -m evals.experiments.recommendation_eval [--users 10] [--repeat 1] [--out evals/results/....json]
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

UNVERIFIED, SELF_REPORTED = "unverified", "self_reported"
BOARD = "eval"


def numbers(text: str) -> set[str]:
    return {n for n in re.findall(r"\d+(?:[.,]\d+)?%?", text or "") if len(n) > 1}


def portfolio(user):
    """희망 직무 한 줄과 근거 제목 한 줄씩. (문서, {근거 제목 줄: 근거 ID})"""
    from contracts import Evidence, EvidenceKind

    titles = {f"- {e.title}": e.evidence_id for e in user.evidence}
    text = "\n".join([user.profile, *titles])
    return Evidence(evidence_id=f"{user.user_id}-PORTFOLIO", version="1", kind=EvidenceKind.PORTFOLIO,
                    author_id=None, title="포트폴리오", excerpt=text, location="문서"), titles


def catalog(postings):
    """데이터셋 공고를 수집 원문·저장 버전 쌍으로 바꾼다. {추천 ID: 데이터셋 공고}도 함께 돌려준다."""
    from backend.app.tools.greenhouse import GreenhousePosting
    from contracts import Posting, Requirement, RequirementLevel

    pairs, by_id = [], {}
    for n, p in enumerate(postings, 1):
        raw = "\n".join(r.text for r in p.requirements)
        source = GreenhousePosting(board=BOARD, job_id=n, company=p.company, title=p.position,
                                   url=f"https://example.invalid/{p.posting_id}", raw_text=raw, deadline=None,
                                   updated_at=None)
        job = Posting(posting_id=source.posting_id, version=1, company=p.company, position=p.position, raw_text=raw,
                      requirements=[Requirement(requirement_id=r.requirement_id, text=r.text,
                                                level=RequirementLevel(r.level)) for r in p.requirements])
        pairs.append((source, job))
        by_id[source.posting_id] = p
    return pairs, by_id


class Recorder:
    """선별 모델의 원래 답(코드가 버리기 전)을 기록한다. 모델 호출은 그대로 넘긴다."""

    def __init__(self, llm) -> None:
        self.llm, self.picks = llm, []

    def with_structured_output(self, schema):
        inner, picks = self.llm.with_structured_output(schema), self.picks

        class Structured:
            def invoke(self, *args, **kwargs):
                answer = inner.invoke(*args, **kwargs)
                picks.extend(answer.items)
                return answer

        return Structured()


def pick_row(user, pick, by_id, titles, labels, lines) -> dict:
    """선별 모델의 답 하나를 정답과 맞춘다."""
    from evals.datasets import retrieval_v2 as data

    posting = by_id.get(pick.posting_id)
    line = pick.portfolio_line.strip()
    requirement = next((r for r in posting.requirements if r.requirement_id == pick.requirement_id), None) \
        if posting else None
    row = {"posting": posting.posting_id if posting else pick.posting_id, "line": line,
           "requirement_id": pick.requirement_id,
           "valid": bool(posting and requirement and line in lines),
           "relevance": data.relevance(user, posting) if posting else None,
           "relevance_relabel": data.relevance(user, posting, labels) if posting else None,
           "line_kind": "experience" if line in titles else "direction" if line == user.profile.strip() else "other",
           "requirement_proven": None, "line_proves_requirement": None}
    if posting and requirement:
        row["requirement_proven"] = bool(data.golds(user, posting, requirement, labels)["lenient"])
        if line in titles:
            row["line_proves_requirement"] = requirement.skill in user.skills.get(titles[line], [])
    return row


def candidate_row(user, candidate, by_id, labels, document) -> dict:
    """recommend가 돌려준 후보 하나의 적합도 결과를 요건마다 확인한다."""
    from contracts import SourceType
    from evals.datasets import retrieval_v2 as data

    posting = by_id[candidate.posting.posting_id]
    texts = {e.evidence_id: e.excerpt for e in [*user.evidence, document]}
    fit = candidate.fit
    rows = []
    for r in posting.requirements:
        m = next((x for x in fit["matches"] if x.requirement_id == r.requirement_id), None)
        if m is None:
            continue
        quoted = " ".join(texts.get(i, "") for i in m.evidence_ids)
        rows.append({"requirement_id": r.requirement_id, "status": m.status.value, "cited": list(m.evidence_ids),
                     "should_not_find": not data.golds(user, posting, r, labels)["lenient"],
                     "unsupported_numbers": sorted(numbers(m.note) - numbers(quoted))})
    sources = {**texts, **{"posting": candidate.posting.raw_text}}
    missing_quotes = [c.source_id for c in fit["citations"]
                      if c.quote.strip() and c.quote.strip() not in (
                          candidate.posting.raw_text if c.source_type == SourceType.POSTING
                          else sources.get(c.source_id, ""))]
    return {"posting": posting.posting_id, "decision": fit["decision"].value,
            "relevance": data.relevance(user, posting), "relevance_relabel": data.relevance(user, posting, labels),
            "interest_requirement": candidate.requirement_id, "interest_status": candidate.interest_status.value,
            "citations": len(fit["citations"]), "quotes_not_in_source": missing_quotes, "rows": rows}


def evaluate(user, postings, labels, *, llm=None, fit_llm=None) -> dict:
    """사용자 한 명에 대해 recommend를 한 번 돌린다."""
    from backend.app.agents.posting_extract import default_llm
    from backend.app.llm.usage import metered, summarize
    from backend.app.services.profiles import MemoryProfiles, Profile
    from backend.app.services.recommendations import recommend
    from evals.datasets import retrieval_v2 as data

    document, titles = portfolio(user)
    lines = {line.strip() for line in document.excerpt.splitlines() if line.strip()}
    authors = sorted({e.author_id for e in user.evidence if e.author_id})
    profiles = MemoryProfiles()
    profiles.put("eval", user.user_id, Profile(evidence=[*user.evidence, document], confirmed_author_ids=authors))
    pairs, by_id = catalog(postings)
    recorder = Recorder(llm or default_llm())
    with metered() as meter:
        candidates = recommend(profiles, "eval", user.user_id, pairs,
                               checked_at=datetime.now(timezone.utc) - timedelta(seconds=1), saved_ids=(),
                               llm=recorder, fit_llm=fit_llm)
    usage = summarize(meter.calls, by_agent=False)
    relevant = [p.posting_id for p in postings if data.relevance(user, p) == 2]
    return {"user": user.user_id, "job": user.job, "group": user.group,
            "relevant_postings": len(relevant),
            "picks": [pick_row(user, p, by_id, titles, labels, lines) for p in recorder.picks],
            "candidates": [candidate_row(user, c, by_id, labels, document) for c in candidates],
            "calls": usage.llm_call_count, "input_tokens": sum(c.input_tokens or 0 for c in meter.calls),
            "output_tokens": sum(c.output_tokens or 0 for c in meter.calls), "cost": usage.total_cost,
            "cost_complete": usage.cost_complete}


def tally(results: list[dict]) -> dict:
    """사용자 결과 여러 개를 합친다. 비율의 분모도 함께 남긴다."""
    picks = [p for r in results for p in r["picks"]]
    valid = [p for p in picks if p["valid"]]
    cands = [c for r in results for c in r["candidates"]]
    rows = [x for c in cands for x in c["rows"]]
    judged = [x for x in rows if x["status"] not in (UNVERIFIED, SELF_REPORTED)]
    experience = [p for p in valid if p["line_kind"] == "experience"]
    return {
        "runs": len(results),
        "picks": len(picks), "dropped_picks": len(picks) - len(valid),
        "irrelevant_picks": sum(p["relevance"] == 0 for p in valid),
        "irrelevant_picks_relabel": sum(p["relevance_relabel"] == 0 for p in valid),
        "picked_relevant": len({(r["user"], p["posting"]) for r in results for p in r["picks"]
                                if p["valid"] and p["relevance"] == 2}),
        "relevant_postings": sum(r["relevant_postings"] for r in results),
        "reason_requirement_unproven": sum(p["requirement_proven"] is False for p in valid),
        "reason_line": {k: sum(p["line_kind"] == k for p in valid) for k in ("direction", "experience", "other")},
        "reason_line_wrong": sum(p["line_proves_requirement"] is False for p in experience),
        "candidates": len(cands), "action": sum(c["decision"] == "ACTION" for c in cands),
        "action_irrelevant": sum(c["decision"] == "ACTION" and c["relevance"] == 0 for c in cands),
        "unsupported_confirm": sum(x["should_not_find"] for x in judged),
        "judged_requirements": len(judged),
        "confirm_without_citation": sum(x["status"] != UNVERIFIED and not x["cited"] for x in rows),
        "unsupported_numbers": sum(bool(x["unsupported_numbers"]) for x in rows),
        "quotes_not_in_source": sum(len(c["quotes_not_in_source"]) for c in cands),
        "calls": sum(r["calls"] for r in results),
        "input_tokens": sum(r["input_tokens"] for r in results),
        "output_tokens": sum(r["output_tokens"] for r in results),
        "cost": round(sum(r["cost"] or 0 for r in results), 6),
        "cost_complete": all(r["cost_complete"] for r in results),
    }


def score(results: list[dict]) -> dict:
    done = [r for r in results if not r.get("error")]
    by_user = {}
    for r in done:
        by_user.setdefault(r["user"], {"job": r["job"], "runs": []})["runs"].append(r)
    return {"total": tally(done),
            "by_user": {u: {"job": v["job"], **tally(v["runs"])} for u, v in sorted(by_user.items())}}


def markdown(result: dict) -> str:
    total = result["summary"]["total"]
    lines = [f"# 추천 이유 평가 ({result['created_at'][:10]})", "",
             f"공급자 {result['provider']}, 반복 {result['repeat']}회, 실패 {len(result['failed'])}건. "
             "가정: 포트폴리오는 희망 직무 한 줄과 근거 제목으로 만든 문서다.", "",
             "| 사용자 | 직군 | 선별 답 | 버림 | 무관 추천 (재라벨) | 관련도 2 추천 | 이유 요건 미증명 | 이유 줄 틀림 "
             "| 후보 | ACTION | 근거 없는 확인 | 인용 없는 확인 | 근거 없는 수치 | 원문에 없는 인용 | 비용 |",
             "|" + "---|" * 15]
    for user, v in [*result["summary"]["by_user"].items(), ("합계", {"job": "", **total})]:
        lines.append(
            f"| {user} | {v['job']} | {v['picks']} | {v['dropped_picks']} | {v['irrelevant_picks']} "
            f"({v['irrelevant_picks_relabel']}) | {v['picked_relevant']}/{v['relevant_postings']} "
            f"| {v['reason_requirement_unproven']} | {v['reason_line_wrong']}/{v['reason_line']['experience']} "
            f"| {v['candidates']} | {v['action']} | {v['unsupported_confirm']}/{v['judged_requirements']} "
            f"| {v['confirm_without_citation']} | {v['unsupported_numbers']} | {v['quotes_not_in_source']} "
            f"| ${v['cost']:.4f} |")
    lines += ["", f"- 이유 줄 종류: 희망 직무 {total['reason_line']['direction']}, 근거 제목 "
              f"{total['reason_line']['experience']}, 그 밖 {total['reason_line']['other']}",
              f"- 무관 공고에 ACTION: {total['action_irrelevant']}",
              f"- 호출 {total['calls']}회, 입력 {total['input_tokens']:,} / 출력 {total['output_tokens']:,} 토큰"]
    return "\n".join(lines) + "\n"


def run(user_limit: int | None, repeat: int) -> dict:
    from evals.datasets import retrieval_v2 as data

    users, postings, labels = data.users()[:user_limit], data.postings(), data.relabels()
    results = []
    for n in range(repeat):
        for user in users:
            try:
                results.append(evaluate(user, postings, labels) | {"repeat": n})
            except Exception as failure:  # 모델 실패도 결과로 남긴다
                results.append({"user": user.user_id, "repeat": n, "error": f"{type(failure).__name__}: {failure}"})
            done = results[-1]
            print(f"{n + 1}/{repeat} {user.user_id} "
                  f"{done.get('error') or (len(done['picks']), len(done['candidates']), done['cost'])}",
                  file=sys.stderr)
    return {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "provider": os.environ.get("LLM_PROVIDER", "").strip().lower() or "openai",
            "model": os.environ.get("OPENAI_MODEL"), "repeat": repeat,
            "failed": [[r["user"], r["error"]] for r in results if r.get("error")],
            "summary": score(results), "details": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--users", type=int, help="앞에서부터 이만큼만. 기본은 10명 전체")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", type=Path, help="JSON 경로. 같은 이름의 .md도 쓴다")
    args = parser.parse_args()
    from backend.app.agents.posting_extract import _load_env

    _load_env()
    if (os.environ.get("LLM_PROVIDER") or "openai").strip().lower() != "openai":
        sys.exit("OpenAI 모드로만 돌린다. LLM_PROVIDER=openai로 지정한다.")
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit(".env나 환경변수에 OPENAI_API_KEY가 필요하다.")
    result = run(args.users, args.repeat)
    report = markdown(result)
    print(report)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        args.out.with_suffix(".md").write_text(report, encoding="utf-8", newline="\n")
        print(f"저장: {args.out}")


if __name__ == "__main__":
    main()
