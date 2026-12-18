"""공고 정정 재평가 평가: 바뀐 요건만 다시 판단할 때의 호출·토큰·비용과 판단 품질을 직군별로 잰다(#115).

검색 평가 v2(#69)의 사용자 10명(직군 모두 다름)마다 관련도 2 공고 하나를 V1로 평가한 뒤, 요건 하나의 문구를 바꾼
V2를 두 방식으로 다시 평가한다. 실제 적합도 자리(reassessment.fit_agent)를 그대로 쓴다.
- 전(all): 바뀌지 않은 요건까지 전부 근거 탐색에 넘긴다(#115 이전 동작. fit_evidence_hash를 주지 않으면 이렇게 된다)
- 후(changed): 바뀐 요건만 넘기고 나머지는 V1 판단을 그대로 둔다

지표(V2 결과)
- 근거 탐색에 넘긴 요건 수, LLM 호출 수, 입력·출력 토큰, 추정 비용(backend/app/llm/usage.py)
- 판단 변화 오탐: 공고도 근거도 그대로인 요건의 상태가 V1과 달라진 수. #112 알림함에 "판단 변화"로 남는다
- 근거 없는 확인: 찾으면 안 되는 요건(lenient 정답 없음)을 미확인이 아닌 상태로 판단한 수
- 인용 없는 확인: 미확인이 아닌데 인용 근거가 없는 요건 수
- 근거 없는 수치: 판단 이유(note)에 있는데 인용한 근거 원문에는 없는 숫자가 나온 요건 수

실제 모델을 부른다. OpenAI 모드로 돌린다(LLM_PROVIDER=openai).

    python -m evals.experiments.correction_eval [--users 10] [--repeat 1] [--out evals/results/....json]
"""
import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

UNVERIFIED = "unverified"
SUFFIX = " (관련 경험을 구체적으로 설명할 수 있는 분)"


def versions(posting):
    """(V1, V2, 바뀐 요건 ID). V2는 마지막 필수 요건(없으면 마지막 요건)의 문구에 SUFFIX를 붙인다."""
    from contracts import Posting, Requirement, RequirementLevel

    requirements = [Requirement(requirement_id=r.requirement_id, text=r.text, level=RequirementLevel(r.level))
                    for r in posting.requirements]
    target = next((r for r in reversed(requirements) if r.level == RequirementLevel.REQUIRED), requirements[-1])
    edited = [r.model_copy(update={"text": r.text + SUFFIX}) if r is target else r for r in requirements]

    def make(version, items):
        return Posting(posting_id=posting.posting_id, version=version, company=posting.company,
                       position=posting.position, requirements=items, raw_text="\n".join(r.text for r in items))

    return make(1, requirements), make(2, edited), target.requirement_id


def numbers(text: str) -> set[str]:
    return {n for n in re.findall(r"\d+(?:[.,]\d+)?%?", text or "") if len(n) > 1}


def judge(user, posting, labels, *, mode: str) -> dict:
    """V1을 평가하고 V2를 mode(all/changed)로 다시 평가한다. 각 단계의 호출과 요건별 결과를 돌려준다."""
    from backend.app.graph.reassessment import fit_agent
    from backend.app.llm.usage import metered, summarize
    from backend.app.services.profiles import MemoryProfiles, Profile
    from contracts import Event, EventType, hash_evidence
    from evals.datasets import retrieval_v2 as data

    v1, v2, changed = versions(posting)
    profiles = MemoryProfiles()
    authors = sorted({e.author_id for e in user.evidence if e.author_id})
    profiles.put("eval", user.user_id, Profile(evidence=user.evidence, confirmed_author_ids=authors))
    asked = []

    def spy(requirements, evidence, llm=None, documents=()):
        from backend.app.agents.fit_search import find_support
        asked.append([r.requirement_id for r in requirements])
        return find_support(requirements, evidence, llm, documents)

    from unittest import mock
    from backend.app.graph import reassessment

    fit = fit_agent(profiles, classify=lambda requirements: set())
    evidence_hash = hash_evidence(user.evidence)

    def event(version):
        return Event(event_id=f"v{version}", type=EventType.POSTING_RECEIVED, session_id="eval", user_id=user.user_id,
                     posting_id=posting.posting_id, posting_version=version, evidence_hash=evidence_hash,
                     received_at=datetime.now(timezone.utc))

    with mock.patch.object(reassessment, "find_support", spy):
        with metered() as first:
            before = fit({"event": event(1), "posting": v1, "evidence": user.evidence})
        state = {"event": event(2), "posting": v2, "evidence": user.evidence, "changed_requirement_ids": [changed],
                 "matches": before["matches"]}
        if mode == "changed":
            state["fit_author_ids"] = before["fit_author_ids"]
            state["fit_evidence_hash"] = evidence_hash  # V1 matches를 이 근거로 만들었다(총괄이 남기는 값)
        asked.clear()
        with metered() as second:
            after = fit(state)

    old = {m.requirement_id: m for m in before["matches"]}
    texts = {e.evidence_id: e.excerpt for e in user.evidence}
    rows = []
    for r in posting.requirements:
        m = next(x for x in after["matches"] if x.requirement_id == r.requirement_id)
        gold = data.golds(user, posting, r, labels)
        quoted = " ".join(texts.get(i, "") for i in m.evidence_ids)
        rows.append({"requirement_id": r.requirement_id, "changed": r.requirement_id == changed,
                     "v1": old[r.requirement_id].status.value, "v2": m.status.value, "cited": m.evidence_ids,
                     "should_not_find": not gold["lenient"], "note": m.note,
                     "unsupported_numbers": sorted(numbers(m.note) - numbers(quoted))})
    calls = summarize(second.calls, by_agent=False)
    return {"user": user.user_id, "job": user.job, "group": user.group, "posting": posting.posting_id, "mode": mode,
            "decision": after["decision"].value, "asked_requirements": sum(map(len, asked)),
            "requirements": len(posting.requirements), "changed": changed,
            "v1_calls": len(first.calls),
            "v2_calls": calls.llm_call_count, "v2_input_tokens": sum(c.input_tokens or 0 for c in second.calls),
            "v2_output_tokens": sum(c.output_tokens or 0 for c in second.calls), "v2_cost": calls.total_cost,
            "v2_cost_complete": calls.cost_complete, "rows": rows}


def score(results: list[dict]) -> dict:
    def total(items, key):
        return sum(r[key] or 0 for r in items)

    out = {}
    for mode in ("all", "changed"):
        part = [r for r in results if r["mode"] == mode and not r.get("error")]
        rows = [(r, x) for r in part for x in r["rows"]]
        out[mode] = {
            "pairs": len(part),
            "asked_requirements": total(part, "asked_requirements"),
            "changed_requirements": len(part),
            "v2_calls": total(part, "v2_calls"),
            "v2_input_tokens": total(part, "v2_input_tokens"),
            "v2_output_tokens": total(part, "v2_output_tokens"),
            "v2_cost": round(total(part, "v2_cost"), 6),
            "false_changes": sum(not x["changed"] and x["v1"] != x["v2"] for _, x in rows),
            "unsupported_confirm": sum(x["should_not_find"] and x["v2"] != UNVERIFIED for _, x in rows),
            "should_not_find": sum(x["should_not_find"] for _, x in rows),
            "confirm_without_citation": sum(x["v2"] != UNVERIFIED and not x["cited"] for _, x in rows),
            "unsupported_numbers": sum(bool(x["unsupported_numbers"]) for _, x in rows),
            "by_user": {},
        }
        for r in part:
            user = out[mode]["by_user"].setdefault(r["user"], {
                "job": r["job"], "asked": 0, "of": 0, "calls": 0, "cost": 0,
                "false_changes": 0, "unsupported_confirm": 0, "confirm_without_citation": 0,
                "unsupported_numbers": 0,
            })
            user["asked"] += r["asked_requirements"]
            user["of"] += r["requirements"]
            user["calls"] += r["v2_calls"]
            user["cost"] += r["v2_cost"]
            for x in r["rows"]:
                user["false_changes"] += int(not x["changed"] and x["v1"] != x["v2"])
                user["unsupported_confirm"] += int(x["should_not_find"] and x["v2"] != UNVERIFIED)
                user["confirm_without_citation"] += int(x["v2"] != UNVERIFIED and not x["cited"])
                user["unsupported_numbers"] += int(bool(x["unsupported_numbers"]))
        for user in out[mode]["by_user"].values():
            user["cost"] = round(user["cost"], 12)
    return out


def run(user_limit: int | None, repeat: int) -> dict:
    from evals.datasets import retrieval_v2 as data

    users, postings, labels = data.users()[:user_limit], data.postings(), data.relabels()
    results = []
    for n in range(repeat):
        for user in users:
            posting = next(p for p in postings if data.relevance(user, p) == 2)
            for mode in ("all", "changed"):
                try:
                    results.append(judge(user, posting, labels, mode=mode) | {"repeat": n})
                except Exception as failure:  # 모델 실패도 결과로 남긴다
                    results.append({"user": user.user_id, "mode": mode, "repeat": n,
                                    "error": f"{type(failure).__name__}: {failure}"})
                done = results[-1]
                print(f"{n + 1}/{repeat} {user.user_id} {mode} "
                      f"{done.get('error') or (done['asked_requirements'], done['v2_calls'])}", file=sys.stderr)
    return {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "provider": os.environ.get("LLM_PROVIDER", "").strip().lower() or "openai",
            "model": os.environ.get("OPENAI_MODEL"), "repeat": repeat,
            "failed": [[r["user"], r["mode"], r["error"]] for r in results if r.get("error")],
            "summary": score(results), "details": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--users", type=int, help="앞에서부터 이만큼만. 기본은 10명 전체")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    from backend.app.agents.posting_extract import _load_env

    _load_env()
    if (os.environ.get("LLM_PROVIDER") or "openai").strip().lower() != "openai":
        sys.exit("OpenAI 모드로만 돌린다. LLM_PROVIDER=openai로 지정한다.")
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit(".env나 환경변수에 OPENAI_API_KEY가 필요하다.")
    result = run(args.users, args.repeat)
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "by_user"} for k, v in result["summary"].items()},
                     ensure_ascii=False, indent=1))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"저장: {args.out}")


if __name__ == "__main__":
    main()
