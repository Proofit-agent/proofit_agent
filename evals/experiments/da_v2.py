"""예제 A의 V2 요건별 판정을 저장된 실행과 대조한다. 모델과 네트워크를 사용하지 않는다.

python -m evals.experiments.da_v2 [--input 파일] [--json]
"""
import argparse
import json
from collections import Counter
from pathlib import Path

from contracts import Evidence, EvidenceKind, MatchStatus, Requirement, RequirementMatch

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "data/examples"
SNAPSHOT = ROOT / "evals/results/da-v2-2026-12-20.json"
POSTING = "learning-agent-junior-v2.md"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def index(rows, key):
    result = {}
    for row in rows:
        k = key(row)
        if k in result:
            raise ValueError(f"중복된 키 {k}")
        result[k] = row
    return result


def requirement_key(req):
    return req.level, " ".join(req.text.split())


def references():
    requirements = load(EXAMPLES / "jobs/requirements.json")["postings"][POSTING]
    expected = load(EXAMPLES / "expected/expected.json")["requirement_map_for_A"][POSTING]
    canonical = index(map(Requirement.model_validate, requirements), requirement_key)
    gold = index(map(RequirementMatch.model_validate, expected), lambda m: m.requirement_id)
    if len(canonical) != len(gold) or {r.requirement_id for r in canonical.values()} != gold.keys():
        raise ValueError("요건표와 정답지 ID 불일치")

    users = index(load(EXAMPLES / "portfolios/users.json")["users"], lambda u: u["user_id"])
    evidence = load(EXAMPLES / "portfolios/evidence.json")["items"]
    items = index(map(Evidence.model_validate, evidence), lambda e: e.evidence_id)

    def personal(user):
        return {key for key in user["registered_evidence_ids"]
                if items[key].kind in (EvidenceKind.COMMIT, EvidenceKind.TIL)
                and items[key].author_id and items[key].author_id in user["confirmed_author_ids"]}

    allowed = personal(users["A"])
    if personal(users["A-docs"]) != allowed or any(set(m.evidence_ids) - allowed for m in gold.values()):
        raise ValueError("정답지와 본인 근거 범위 불일치")
    commits = {key for key in allowed if items[key].kind == EvidenceKind.COMMIT}
    return canonical, gold, allowed, commits


def evaluate(snapshot):
    if snapshot["posting"] != POSTING or not snapshot["runs"]:
        raise ValueError("비어 있거나 다른 공고의 실행 기록")
    canonical, gold, allowed, commits = references()
    catalog = index(map(Requirement.model_validate, snapshot["requirements"]), lambda r: r.requirement_id)
    for raw_id, req in catalog.items():
        target = canonical.get(requirement_key(req))
        if target is None or (raw_id in gold and target.requirement_id != raw_id):
            raise ValueError(f"요건 문구 또는 등급 확인 필요 {raw_id}")

    runs = snapshot["runs"]
    index(runs, lambda r: r["step_fit_id"])
    index(runs, lambda r: r["fit_search_id"])
    levels = {q.requirement_id: q.level for q in canonical.values()}
    rows = []
    for run in runs:
        if run["user"] not in ("A", "A-docs"):
            raise ValueError("V2 예제 A의 증빙을 사용하는 실행만 비교 가능")
        matches = index(map(RequirementMatch.model_validate, run["matches"]), lambda m: m.requirement_id)
        proposed = {k: MatchStatus(v) for k, v in run["proposed"].items()}
        # 추출 ID가 달라도 문구와 등급이 같으면 같은 요건이다. 한 실행에서 두 번 매칭하면 중단한다.
        keys = matches.keys() | proposed.keys()
        if keys - catalog.keys():
            raise ValueError("요건 목록에 없는 ID")
        actual = index(keys, lambda k: canonical[requirement_key(catalog[k])].requirement_id)
        for key, expected in gold.items():
            source = actual.get(key)
            match = matches.get(source)
            status = match.status if match else None
            cited = set(match.evidence_ids) if match else set()
            wanted = set(expected.evidence_ids)
            # 상태 일치와 별도로 출처 검증. TIL만으로 직접 구현을 확인할 수 없다.
            inconsistent = (
                (status == MatchStatus.UNVERIFIED and bool(cited))
                or (status == MatchStatus.SELF_REPORTED and (not cited or bool(cited & commits)))
                or (status in (MatchStatus.PARTIAL, MatchStatus.CONFIRMED) and not cited & commits)
            )
            rows.append(dict(
                event=run["event"], step_fit_id=run["step_fit_id"], requirement_id=key, level=levels[key],
                expected=expected.status, proposed=proposed.get(source), final=status,
                overclaim=status == MatchStatus.CONFIRMED and status != expected.status,
                missing_evidence=sorted(wanted - cited), extra_evidence=sorted(cited - wanted),
                invalid_evidence=sorted(cited - allowed),
                inconsistent=inconsistent,
            ))
    return rows


def report(rows):
    yield "| 요건 | 기대 | DA 일치 | 최종 일치 | 최종 분포 | 과대 확인 | 빠진 ID | 추가 ID | 본인 밖 ID |"
    yield "|---|---|---|---|---|---|---|---|---|"
    for key in [*dict.fromkeys(r["requirement_id"] for r in rows), None]:
        group = [r for r in rows if key is None or r["requirement_id"] == key]
        counts = Counter(r["final"].value if r["final"] else "누락" for r in group)
        dist = ", ".join(f"{k} {n}" for k, n in sorted(counts.items()))
        hits = [sum(r[field] == r["expected"] for r in group) for field in ("proposed", "final")]
        ids = [sum(len(r[field]) for r in group)
               for field in ("missing_evidence", "extra_evidence", "invalid_evidence")]
        expected = group[0]["expected"].value if key else "-"
        n = len(group)
        yield (f"| {key or '전체'} | {expected} | {hits[0]}/{n} | {hits[1]}/{n} | {dist} | "
               f"{sum(r['overclaim'] for r in group)} | {ids[0]} | {ids[1]} | {ids[2]} |")
    yield ""
    for level, label in (("required", "필수"), ("preferred", "우대")):
        group = [r for r in rows if r["level"] == level]
        yield f"- {label} 최종 일치 {sum(r['final'] == r['expected'] for r in group)}/{len(group)}"
    transitions = Counter((r["proposed"] == r["expected"], r["final"] == r["expected"]) for r in rows)
    yield f"- 불일치 → 일치 {transitions[False, True]}건, 일치 → 불일치 {transitions[True, False]}건"
    yield f"- 상태와 증빙 종류가 맞지 않는 판정 {sum(r['inconsistent'] for r in rows)}건"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=SNAPSHOT)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    results = evaluate(load(args.input))
    print(json.dumps(results, ensure_ascii=False, indent=2) if args.json else "\n".join(report(results)))
