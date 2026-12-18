"""추천 이유 평가: 신규 공고 추천(recommendations.recommend)의 관련도·추천 이유·근거 연결을 직군별로 잰다(#126).

검색 평가 v2(#69)의 사용자 10명(직군 모두 다름)마다 실제 recommend를 돌린다. 후보 선별 모델과 적합도
(reassessment.fit_agent)는 제품 코드 그대로이고, 선별 모델의 원래 답만 옆에서 기록한다.

strict: 운영(recommend_all)은 strict=True라 원문에 없는 답이 하나라도 나오면 그 사용자의 주기 전체가 실패하고
다음 주기에 다시 돈다. 평가는 답을 모두 보려고 strict=False로 돌리고, 운영 결과는 기록한 답에서 계산한다.
첫 잘못된 답까지 모델의 답은 두 모드가 같고, 그 뒤는 운영에서 실패로 끝나기 때문이다(그 뒤 적합도 비용은 운영에서는 안 쓴다).

후보 공고: 운영은 사용자별로 한 주기에 공고 20개까지 한 번에 고른다(recommendations._pending). 그래서 사용자마다
관련도 1 이상 공고 전부(최대 8개)에 관련도 0 공고를 채워 20개를 만들고, 사용자별 고정 시드로 섞어 한 번에 준다.
공고 50개를 다 주면 recommend가 20개씩 나눠 묻고 후보 3개에서 멈춰서, 결과가 공고 ID 순서에 좌우된다.

가정: 데이터셋 사용자에게는 포트폴리오 문서가 없다. 희망 직무 한 줄과 근거 제목을 한 줄씩 적은 문서를 만들어 쓴다.
선별 모델은 근거 제목 목록(함정 근거 포함)을 그대로 보므로, 산문 포트폴리오보다 정보가 많다.

지표
- 운영 결과(strict): 실패한 실행 수, 실패하지 않은 실행의 관련도 2 추천 수
- 선별 답: recommend의 규칙을 그대로 따라 각 답을 used(후보 판단으로 감), invalid(한 줄·요건·공고가 원문에 없음),
  duplicate(이미 고른 공고), stopped(후보 3개 뒤)로 나눈다. 아래 관련도·이유 지표는 used만 센다
- 관련도: 추천한 공고의 관련도(skill 정답, 재라벨 정답). 무관(0) 추천 수, 관련도 2 추천 수 / min(3, 관련도 2 공고 수)
- 추천 이유: 고른 요건이 사용자 근거로 증명되는가(lenient), 근거 제목 줄을 댔다면 그 근거가 요건을 증명하는가(skill)
- 근거 연결(후보의 적합도 결과, 요건마다): 미확인이 아닌데 인용한 근거가 lenient 정답에 없는 수(잘못 연결).
  본인 진술(TIL만 인용)도 센다. 화면에 근거 제목으로 보이기 때문이다
- 확인됨·일부 중 정답 근거가 없는 요건(근거 없는 확인). U03~U10은 커밋 근거가 없어 TIL만 인용하면 본인 진술이 되므로
  이 지표와 ACTION은 사실상 U01·U02만 잰다
- 회귀 확인(제품 코드가 이미 막아 0이어야 한다): 인용 없는 확인, 근거 원문에 없는 수치, 원문에 없는 인용
- 호출·토큰·추정 비용(backend/app/llm/usage.py). 임베딩 호출은 LangChain 콜백을 거치지 않아 빠진다. 실패한 실행도 센다

실제 모델을 부른다. OpenAI 모드로 돌린다(LLM_PROVIDER=openai).

    python -m evals.experiments.recommendation_eval [--users 10] [--repeat 1] [--out evals/results/....json]
"""
import argparse
import json
import os
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

UNVERIFIED = "unverified"
STRONG = ("confirmed", "partial")
BOARD = "eval"
BATCH, LIMIT = 20, 3  # recommendations._pending의 주기당 공고 수, recommend의 후보 수


def numbers(text: str) -> set[str]:
    return {n for n in re.findall(r"\d+(?:[.,]\d+)?%?", text or "") if len(n) > 1}


def portfolio(user):
    """희망 직무 한 줄과 근거 제목 한 줄씩. (문서, {근거 제목 줄: 근거 ID})"""
    from contracts import Evidence, EvidenceKind

    titles = {f"- {e.title}": e.evidence_id for e in user.evidence}
    text = "\n".join([user.profile, *titles])
    return Evidence(evidence_id=f"{user.user_id}-PORTFOLIO", version="1", kind=EvidenceKind.PORTFOLIO,
                    author_id=None, title="포트폴리오", excerpt=text, location="문서"), titles


def choose(user, postings, size: int = BATCH):
    """관련도 1 이상 공고 전부와 관련도 0 공고로 size개를 채워 사용자별 고정 순서로 섞는다."""
    from evals.datasets import retrieval_v2 as data

    rng = random.Random(user.user_id)
    related = [p for p in postings if data.relevance(user, p) > 0]
    others = [p for p in postings if data.relevance(user, p) == 0]
    chosen = related[:size] + rng.sample(others, max(0, size - len(related)))
    rng.shuffle(chosen)
    return chosen


def catalog(postings):
    """데이터셋 공고를 수집 원문·저장 버전 쌍으로 바꾼다. {추천 ID: 데이터셋 공고}도 함께 돌려준다."""
    from backend.app.tools.greenhouse import GreenhousePosting
    from contracts import Posting, Requirement, RequirementLevel

    pairs, by_id = [], {}
    for p in postings:
        raw = "\n".join(r.text for r in p.requirements)
        number = int(p.posting_id[1:3])  # P01-... → 1. ID 순서로 번호를 매기지 않아 다른 공고를 짐작하기 어렵다
        source = GreenhousePosting(board=BOARD, job_id=number, company=p.company, title=p.position,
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


def replay(picks, by_id, lines) -> list[str]:
    """recommend가 한 번의 선별에서 각 답을 어떻게 다뤘는지 같은 규칙으로 다시 따른다.

    적합도가 SILENT면 recommend는 후보로 남기지 않지만 답은 used로 둔다(선별 모델의 답 평가이기 때문이다).
    그 공고를 다시 고르면 recommend는 원문에 없는 답(invalid)으로 보지만 여기서는 duplicate로 센다. 이 평가에서
    공고 요건에는 필수 요건이 있어 적합도가 SILENT를 내지 않으므로 결과는 같다.
    """
    chosen, out = set(), []
    for pick in picks:
        posting = by_id.get(pick.posting_id)
        if len(chosen) == LIMIT:
            out.append("stopped")
        elif pick.posting_id in chosen:
            out.append("duplicate")
        elif (not posting or pick.portfolio_line.strip() not in lines
              or pick.requirement_id not in {r.requirement_id for r in posting.requirements}):
            out.append("invalid")
        else:
            chosen.add(pick.posting_id)
            out.append("used")
    return out


def pick_row(user, pick, by_id, titles, labels, state: str) -> dict:
    """선별 모델의 답 하나를 정답과 맞춘다."""
    from evals.datasets import retrieval_v2 as data

    posting = by_id.get(pick.posting_id)
    line = pick.portfolio_line.strip()
    requirement = next((r for r in posting.requirements if r.requirement_id == pick.requirement_id), None) \
        if posting else None
    row = {"posting": posting.posting_id if posting else pick.posting_id, "line": line,
           "requirement_id": pick.requirement_id, "state": state,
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
        gold = set(data.golds(user, posting, r, labels)["lenient"])
        quoted = " ".join(texts.get(i, "") for i in m.evidence_ids)
        rows.append({"requirement_id": r.requirement_id, "status": m.status.value, "cited": list(m.evidence_ids),
                     "gold": sorted(gold), "wrong_link": m.status.value != UNVERIFIED
                     and not set(m.evidence_ids) <= gold,
                     "unsupported_numbers": sorted(numbers(m.note) - numbers(quoted))})
    missing_quotes = [c.source_id for c in fit["citations"]
                      if c.quote.strip() and c.quote.strip() not in (
                          candidate.posting.raw_text if c.source_type == SourceType.POSTING
                          else texts.get(c.source_id, ""))]
    return {"posting": posting.posting_id, "decision": fit["decision"].value,
            "relevance": data.relevance(user, posting), "relevance_relabel": data.relevance(user, posting, labels),
            "interest_requirement": candidate.requirement_id, "interest_status": candidate.interest_status.value,
            "citations": len(fit["citations"]), "quotes_not_in_source": missing_quotes, "rows": rows}


def usage(calls) -> dict:
    from backend.app.llm.usage import summarize

    total = summarize(calls, by_agent=False) if calls else None
    return {"calls": len(calls), "input_tokens": sum(c.input_tokens or 0 for c in calls),
            "output_tokens": sum(c.output_tokens or 0 for c in calls),
            "cost": total.total_cost if total else 0.0, "cost_complete": bool(total and total.cost_complete)}


def evaluate(user, postings, labels, *, llm=None, fit_llm=None) -> dict:
    """사용자 한 명에 대해 recommend를 한 번 돌린다. 실패해도 쓴 호출은 남긴다."""
    from backend.app.agents.posting_extract import default_llm
    from backend.app.llm.usage import metered
    from backend.app.services.profiles import MemoryProfiles, Profile
    from backend.app.services.recommendations import recommend
    from evals.datasets import retrieval_v2 as data

    document, titles = portfolio(user)
    lines = {line.strip() for line in document.excerpt.splitlines() if line.strip()}
    authors = sorted({e.author_id for e in user.evidence if e.author_id})
    profiles = MemoryProfiles()
    profiles.put("eval", user.user_id, Profile(evidence=[*user.evidence, document], confirmed_author_ids=authors))
    offered = choose(user, postings)
    pairs, by_id = catalog(offered)
    recorder = Recorder(llm or default_llm())
    base = {"user": user.user_id, "job": user.job, "group": user.group,
            "has_commits": any(e.kind.value == "commit" for e in user.evidence),
            "offered": [p.posting_id for p in offered],
            "relevant_offered": sum(data.relevance(user, p) == 2 for p in offered)}
    with metered() as meter:
        try:
            candidates = recommend(profiles, "eval", user.user_id, pairs,
                                   checked_at=datetime.now(timezone.utc) - timedelta(seconds=1), saved_ids=(),
                                   llm=recorder, fit_llm=fit_llm)
        except Exception as failure:  # 모델 실패도 결과로 남긴다. 쓴 비용은 센다
            return base | usage(meter.calls) | {"error": f"{type(failure).__name__}: {failure}"}
    states = replay(recorder.picks, by_id, lines)
    return base | usage(meter.calls) | {
        "picks": [pick_row(user, p, by_id, titles, labels, s) for p, s in zip(recorder.picks, states)],
        "candidates": [candidate_row(user, c, by_id, labels, document) for c in candidates]}


def tally(results: list[dict]) -> dict:
    """사용자 결과 여러 개를 합친다. 비율의 분모도 함께 남긴다. 실패한 실행은 비용만 더한다."""
    done = [r for r in results if not r.get("error")]
    picks = [p for r in done for p in r["picks"]]
    used = [p for p in picks if p["state"] == "used"]
    cands = [c for r in done for c in r["candidates"]]
    rows = [x for c in cands for x in c["rows"]]
    strong = [x for x in rows if x["status"] in STRONG]
    linked = [x for x in rows if x["status"] != UNVERIFIED]
    experience = [p for p in used if p["line_kind"] == "experience"]
    strict = [r for r in done if all(p["state"] != "invalid" for p in r["picks"])]
    return {
        "runs": len(done), "failed": len(results) - len(done),
        "strict_failed": len(done) - len(strict),
        "strict_relevant_picks": sum(p["state"] == "used" and p["relevance"] == 2 for r in strict for p in r["picks"]),
        "picks": len(picks), **{state: sum(p["state"] == state for p in picks)
                                for state in ("used", "invalid", "duplicate", "stopped")},
        "irrelevant_picks": sum(p["relevance"] == 0 for p in used),
        "irrelevant_picks_relabel": sum(p["relevance_relabel"] == 0 for p in used),
        "relevant_picks": sum(p["relevance"] == 2 for p in used),
        "relevant_possible": sum(min(LIMIT, r["relevant_offered"]) for r in done),
        "reason_requirement_unproven": sum(p["requirement_proven"] is False for p in used),
        "reason_line": {k: sum(p["line_kind"] == k for p in used) for k in ("direction", "experience", "other")},
        "reason_line_wrong": sum(p["line_proves_requirement"] is False for p in experience),
        "candidates": len(cands), "action": sum(c["decision"] == "ACTION" for c in cands),
        "action_irrelevant": sum(c["decision"] == "ACTION" and c["relevance"] == 0 for c in cands),
        "linked_requirements": len(linked), "wrong_link": sum(x["wrong_link"] for x in linked),
        "strong_requirements": len(strong), "unsupported_confirm": sum(not x["gold"] for x in strong),
        "guard_confirm_without_citation": sum(not x["cited"] for x in linked),
        "guard_unsupported_numbers": sum(bool(x["unsupported_numbers"]) for x in rows),
        "guard_quotes_not_in_source": sum(len(c["quotes_not_in_source"]) for c in cands),
        "calls": sum(r["calls"] for r in results),
        "input_tokens": sum(r["input_tokens"] for r in results),
        "output_tokens": sum(r["output_tokens"] for r in results),
        "cost": round(sum(r["cost"] or 0 for r in results), 6),
        "cost_complete": all(r["cost_complete"] for r in results),
    }


def score(results: list[dict]) -> dict:
    by_user = {}
    for r in results:
        by_user.setdefault(r["user"], {"job": r["job"], "has_commits": r["has_commits"], "runs": []})["runs"].append(r)
    return {"total": tally(results),
            "by_user": {u: {"job": v["job"], "has_commits": v["has_commits"], **tally(v["runs"])}
                        for u, v in sorted(by_user.items())}}


def markdown(result: dict) -> str:
    total = result["summary"]["total"]
    lines = [f"# 추천 이유 평가 ({result['created_at'][:10]})", "",
             f"공급자 {result['provider']}, 모델 {result.get('model') or '-'}, 반복 {result['repeat']}회, 실패 {len(result['failed'])}건. "
             f"사용자마다 공고 {BATCH}개(관련도 1 이상 전부 + 관련도 0)를 한 번에 준다. "
             "포트폴리오는 희망 직무 한 줄과 근거 제목으로 만든 문서다.", "",
             "| 사용자 | 직군 | 커밋 근거 | 선별 답 (쓰임/버림/중복/멈춤) | 무관 추천 (재라벨) | 관련도 2 추천 "
             "| 이유 요건 미증명 | 이유 줄 틀림 | 후보 | ACTION | 잘못 연결 | 근거 없는 확인 | 비용 |",
             "|" + "---|" * 13]
    for user, v in [*result["summary"]["by_user"].items(), ("합계", {"job": "", "has_commits": None, **total})]:
        commits = "" if v["has_commits"] is None else "있음" if v["has_commits"] else "없음"
        lines.append(
            f"| {user} | {v['job']} | {commits} | {v['picks']} ({v['used']}/{v['invalid']}/{v['duplicate']}/"
            f"{v['stopped']}) | {v['irrelevant_picks']} ({v['irrelevant_picks_relabel']}) "
            f"| {v['relevant_picks']}/{v['relevant_possible']} | {v['reason_requirement_unproven']} "
            f"| {v['reason_line_wrong']}/{v['reason_line']['experience']} | {v['candidates']} | {v['action']} "
            f"| {v['wrong_link']}/{v['linked_requirements']} | {v['unsupported_confirm']}/{v['strong_requirements']} "
            f"| ${v['cost']:.4f} |")
    lines += ["", f"- 이유 줄 종류: 희망 직무 {total['reason_line']['direction']}, 근거 제목 "
              f"{total['reason_line']['experience']}, 그 밖 {total['reason_line']['other']}",
              f"- 운영(strict=True)이었다면: {total['runs']}번 중 {total['strict_failed']}번이 원문에 없는 답 때문에 "
              f"실패해 추천이 없고, 관련도 2 추천은 {total['strict_relevant_picks']}/{total['relevant_possible']}",
              f"- 무관 공고에 ACTION: {total['action_irrelevant']}",
              f"- 회귀 확인(0이어야 한다): 인용 없는 확인 {total['guard_confirm_without_citation']}, 근거 원문에 없는 수치 "
              f"{total['guard_unsupported_numbers']}, 원문에 없는 인용 {total['guard_quotes_not_in_source']}",
              f"- 호출 {total['calls']}회, 입력 {total['input_tokens']:,} / 출력 {total['output_tokens']:,} 토큰. "
              "임베딩 호출은 빠졌다"]
    return "\n".join(lines) + "\n"


def model_name() -> str:
    from backend.app.agents.posting_extract import DEFAULT_MODEL

    return os.environ.get("OPENAI_MODEL") or DEFAULT_MODEL


def run(user_limit: int | None, repeat: int) -> dict:
    from evals.datasets import retrieval_v2 as data

    users, postings, labels = data.users()[:user_limit], data.postings(), data.relabels()
    results = []
    for n in range(repeat):
        for user in users:
            results.append(evaluate(user, postings, labels) | {"repeat": n})
            done = results[-1]
            print(f"{n + 1}/{repeat} {user.user_id} "
                  f"{done.get('error') or (len(done['picks']), len(done['candidates']), done['cost'])}",
                  file=sys.stderr)
    return {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "provider": os.environ.get("LLM_PROVIDER", "").strip().lower() or "openai",
            "model": model_name(), "repeat": repeat,
            "failed": [[r["user"], r["repeat"], r["error"]] for r in results if r.get("error")],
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
