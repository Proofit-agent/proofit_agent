"""skill 정답과 블라인드 재라벨(relabel.json)을 대조해 어긋난 목록을 남긴다(#69).

    python -m evals.experiments.relabel_compare [--out evals/results/retrieval-v2-relabel-diff.json]
"""
import argparse
import json
from collections import Counter
from pathlib import Path

from evals.datasets import retrieval_v2 as data


def compare() -> dict:
    users = {u.user_id: u for u in data.users()}
    postings = {p.posting_id: p for p in data.postings()}
    labels = data.relabels()
    doubtful = {(x["user_id"], x["posting_id"], x["requirement_id"]): set(x["doubtful"]) for x in json.loads(
        (data.ROOT / "relabel.json").read_text(encoding="utf-8"))["labels"]}
    both = agree = 0
    only_skill, only_relabel, by_skill = [], [], Counter()
    for (uid, pid, rid), theirs in sorted(labels.items()):
        u, p = users[uid], postings[pid]
        r = next(r for r in p.requirements if r.requirement_id == rid)
        ours = set(u.gold(r))
        both += len(ours & theirs)
        agree += bool(ours) == bool(theirs)
        key = {"user": uid, "posting": pid, "requirement_id": rid, "skill": r.skill, "requirement": r.text}
        for e in sorted(ours - theirs):
            only_skill.append({**key, "evidence": e, "relabel_doubtful": e in doubtful[(uid, pid, rid)]})
            by_skill[r.skill] += 1
        for e in sorted(theirs - ours):
            only_relabel.append({**key, "evidence": e})
            by_skill[r.skill] += 1
    grades = [{"user": uid, "posting": pid, "skill": data.relevance(users[uid], postings[pid]),
               "relabel": data.relevance(users[uid], postings[pid], labels)}
              for uid, pid in sorted({(k[0], k[1]) for k in labels})]
    return {"requirements": len(labels),
            "requirement_agreement": round(agree / len(labels), 4),  # 정답 있음/없음 판단이 같은 비율
            "pairs_both": both, "pairs_only_skill": len(only_skill), "pairs_only_relabel": len(only_relabel),
            "skills_with_most_disagreement": by_skill.most_common(15),
            "grade_differences": [g for g in grades if g["skill"] != g["relabel"]],
            "only_skill": only_skill, "only_relabel": only_relabel}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("evals/results/retrieval-v2-relabel-diff.json"))
    args = parser.parse_args()
    result = compare()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if not k.startswith("only_")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
