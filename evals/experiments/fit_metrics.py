"""요건 판정 기록에서 정확도, 확인됨의 정밀도·재현율, 과대·과소 확인, 비용을 센다(#146). 모델과 네트워크를 쓰지 않는다.

    python -m evals.experiments.fit_metrics evals/results/da-v2-2026-12-22-before.json evals/results/da-v2-2026-12-22-parts.json

da_v2_run과 direct_work_eval이 남긴 파일을 모두 읽는다. 여러 파일을 주면 나란히 보여 준다.
정답이 여럿이면(예: partial|unverified) 그중 하나면 맞다. 정답을 정하지 못한 요건(null)은 점수에서 빼고 따로 센다.
실패한 실행의 요건은 분모에 남기고 틀린 것으로 센다.
"""
import argparse
from collections import Counter
from pathlib import Path
from statistics import median

from evals.experiments.da_v2 import EXAMPLES, evaluate, load, references

CONFIRMED = "confirmed"


def rows_of(record: dict) -> list[dict]:
    """요건별 {id, expected, proposed, final}. 답이 없으면 None이다."""
    if "rows" in record:
        return record["rows"]
    value = lambda status: status.value if status else None  # noqa: E731
    rows = [{"id": r["requirement_id"], "expected": r["expected"].value, "proposed": value(r["proposed"]),
             "final": value(r["final"])} for r in evaluate(record)]
    gold = references()[1]
    for _ in record.get("failed", []):
        rows += [{"id": key, "expected": match.status.value, "proposed": None, "final": None} for key, match in gold.items()]
    return rows


def quotes_of(record: dict) -> tuple[int, int]:
    """(원문의 한 줄과 같은 인용, 모델이 쓴 전체 인용). 최종 결과의 인용은 이미 원문으로 바꾼 것이라 세지 않는다."""
    from backend.app.agents.fit_search import _key

    source = {e["evidence_id"]: e["excerpt"].splitlines() for e in load(EXAMPLES / "portfolios/evidence.json")["items"]}
    source |= record.get("evidence", {})
    given = [q for run in record.get("runs", []) for quotes in run.get("given", {}).values() for q in quotes]
    return sum(_key(text.strip().removeprefix(f"[{key}]")) in {_key(line) for line in source.get(key, ())}
               for key, text in given), len(given)


def metrics(record: dict) -> dict:
    rows = rows_of(record)
    scored = [r for r in rows if r["expected"] is not None]
    right = [r for r in scored if r["final"] in r["expected"].split("|")]
    said = [r for r in scored if r["final"] == CONFIRMED]
    over = [r for r in said if CONFIRMED not in r["expected"].split("|")]
    gold = [r for r in scored if r["expected"] == CONFIRMED]
    under = [r for r in gold if r["final"] != CONFIRMED]
    broken = [r for r in scored if r.get("proposed") in r["expected"].split("|") and r not in right]
    calls = [c for run in [*record.get("runs", []), *record.get("failed", [])] for c in run.get("calls", [])]
    seconds = [run["seconds"] for run in record.get("runs", []) if "seconds" in run]
    exact, total = quotes_of(record)
    grades = [g for g in record.get("grades", []) if g["expected"]]
    beyond = [g for g in record.get("grades", []) if not g["expected"] and g["got"] == "direct"]
    return {
        "판정": len(scored), "정답 미정": len(rows) - len(scored), "정답 일치": len(right),
        "정확도": _rate(len(right), len(scored)),
        "confirmed 정밀도": _rate(len(said) - len(over), len(said)),
        "confirmed 재현율": _rate(len(gold) - len(under), len(gold)),
        "과대 확인": f"{len(over)} ({_rate(len(over), len(scored))})", "과소 확인": f"{len(under)} ({_rate(len(under), len(scored))})",
        "모델이 맞혔는데 후처리에서 틀림": len(broken), "답이 빠진 요건": sum(None in (r.get("proposed", ""), r["final"]) for r in rows),
        "실패한 실행": len(record.get("failed", [])), "모델이 쓴 인용 중 원문과 같은 것": f"{exact}/{total}" if total else "-",
        "줄별 직접 기여 판정": _rate(sum(g["right"] for g in grades), len(grades)) if grades else "-",
        "정답에 없는 작업까지 직접으로 봄": len(beyond) if grades else "-",
        "모델 호출": len(calls) or "-", "응답 시간 중앙값(초)": round(median(seconds), 1) if seconds else "-",
        "비용(USD)": round(sum(c["cost"] or 0 for c in calls), 4) if calls else "-",
    }


def confusion(record: dict) -> Counter:
    return Counter((r["expected"] or "미정", r["final"] or "없음") for r in rows_of(record))


def _rate(part: int, whole: int) -> str:
    return f"{part / whole:.1%}" if whole else "-"


def report(records: dict[str, dict]) -> str:
    table = {name: metrics(record) for name, record in records.items()}
    lines = ["| 지표 | " + " | ".join(table) + " |", "|---|" + "---:|" * len(table)]
    lines += [f"| {key} | " + " | ".join(str(m[key]) for m in table.values()) + " |" for key in next(iter(table.values()))]
    for name, record in records.items():
        cells, finals = confusion(record), ["confirmed", "partial", "self_reported", "unverified", "없음"]
        lines += ["", f"{name}: 정답(세로)과 최종 판정(가로)", "", "| 정답 | " + " | ".join(finals) + " |",
                  "|---|" + "---:|" * len(finals)]
        lines += [f"| {e.replace('|', ' 또는 ')} | " + " | ".join(str(cells[e, f]) for f in finals) + " |"
                  for e in sorted({e for e, _ in cells})]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("records", type=Path, nargs="+")
    print(report({path.stem: load(path) for path in parser.parse_args().records}))
