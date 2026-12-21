"""#145 V2의 최종 인용에 개인 기여 범위 제한만 적용한다. 결과 JSON은 표준 출력으로 보낸다."""
import argparse
import json
from pathlib import Path

from backend.app.agents.contribution import scope_limit

ROOT = Path(__file__).resolve().parents[2]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def replay(snapshot):
    # 원본 실행에는 세부 작업 번호가 없다. 당시 검토를 통과한 줄만 읽고 새 번호는 추측하지 않는다.
    kept = load(ROOT / "evals/results/da-v2-confirmed-lines.json")
    evidence = load(ROOT / "data/examples/portfolios/evidence.json")["items"]
    sources = {e["evidence_id"]: e for e in evidence}
    requirements = {r["requirement_id"]: r["text"] for r in snapshot["requirements"]}
    for run in snapshot["runs"]:
        confirmed = kept.pop(run["fit_search_id"])
        for match in run["matches"]:
            if match["status"] != "confirmed":
                continue
            key = match["requirement_id"]
            refs = confirmed.pop(key)
            if set(refs) != set(match["evidence_ids"]):
                raise ValueError(f"{key} 인용 출처 불일치")
            lines = []
            for source, numbers in refs.items():
                original = sources[source]["excerpt"].splitlines()
                if not numbers or any(n < 1 or n > len(original) for n in numbers):
                    raise ValueError(f"{source} 원문 줄 번호 확인 필요")
                if sources[source]["kind"] == "commit":
                    lines.extend(original[n - 1] for n in numbers)
            if scope_limit(requirements[key], lines):
                match["status"] = "partial"
        if confirmed:
            raise ValueError("실행에 없는 확인 요건")
    if kept:
        raise ValueError("재생하지 않은 실행")
    return snapshot


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(load(args.snapshot)), ensure_ascii=False))
