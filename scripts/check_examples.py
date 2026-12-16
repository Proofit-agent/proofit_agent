"""예제 데이터 검사: 인용이 실제 커밋에 있는지, 파일끼리 맞는지, 팀원 정보가 없는지 확인한다.

사용: python scripts/check_examples.py <프로젝트들이 들어 있는 상위 폴더>
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "examples"
sys.path.insert(0, str(ROOT))

import contracts  # noqa: E402  (pip install -r backend/requirements.txt 필요)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, encoding="utf-8", check=True).stdout


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def main(root: Path) -> int:
    errors: list[str] = []
    evidence_file, users_file, expected = load("portfolios/evidence.json"), load("portfolios/users.json"), load("expected/expected.json")
    items = {e["evidence_id"]: e for e in evidence_file["items"]}
    users = {u["user_id"]: u for u in users_file["users"]}

    # 1. 인용한 문구와 코드가 실제 커밋에 있는가. 본인 기록(til)은 사용자가 입력한 문장 그대로인가
    authors: dict[str, set[str]] = {}
    for key, e in items.items():
        excerpt = e["excerpt"].splitlines()
        if e["kind"] == "til":
            owners = [u for u in users.values() if key in u["registered_evidence_ids"]]
            errors += [f"{key}: {u['user_id']}가 입력한 문장이 아님: {x}" for u in owners for x in excerpt
                       if x not in u["self_statements"]]
            errors += [f"{key}: 본인 기록인데 author-01이 아님"] if e["author_id"] != "author-01" else []
            continue
        info = evidence_file["source_info"][key]
        repo = root / info["repo"]
        # 위치: [커밋 메시지, ]파일:줄,줄[, 파일:줄 ...]. 코드 줄은 excerpt 끝에 파일 순서대로 있다
        files = [part.rsplit(":", 1) for part in e["location"].removeprefix("커밋 메시지, ").split(", ")]
        files = [(file, [int(n) for n in numbers.split(",")]) for file, numbers in files]
        count = sum(len(numbers) for _, numbers in files)
        code, said = excerpt[len(excerpt) - count:], excerpt[:len(excerpt) - count]
        added = []
        for file, numbers in files:
            lines, code = code[:len(numbers)], code[len(numbers):]
            source = git(repo, "show", f"{e['version']}:{file}").splitlines()
            errors += [f"{key}: {file}:{n}에 없음: {x}" for n, x in zip(numbers, lines) if source[n - 1:n] != [x]]
            if e["kind"] != "team_doc":
                diff = git(repo, "show", "--format=", e["version"], "--", file).splitlines()
                news = {line[1:] for line in diff if line.startswith("+")}
                errors += [f"{key}: 이 커밋이 {file}에 추가한 코드가 아님: {x}" for x in lines if x not in news]
        if e["kind"] == "team_doc":
            errors += [f"{key}: 위치를 알 수 없는 문구: {x}" for x in said]
            continue
        message = git(repo, "show", "-s", "--format=%B", e["version"])
        errors += [f"{key}: 커밋 메시지에 없음: {x}" for x in said if x not in message]
        if info["ai_coauthored"] != ("co-authored-by: claude" in message.lower()):
            errors.append(f"{key}: ai_coauthored 값이 커밋과 다름")
        authors.setdefault(e["author_id"], set()).add(git(repo, "show", "-s", "--format=%an", e["version"]).strip())
    names = [n for group in authors.values() for n in group]
    if any(len(group) != 1 for group in authors.values()) or len(set(names)) != len(authors):
        errors.append("author_id와 실제 작성자가 1:1로 맞지 않음")

    # 2. 인용한 근거가 본인 커밋이고, 그 사용자가 등록했거나 이번에 추가한 것인가
    def check_usable(where: str, ids: list[str], user_id: str, trigger: str = "") -> None:
        user = users[user_id]
        added = trigger.removeprefix("등록: ").split(", ") if trigger.startswith("등록: ") else []
        for i in ids:
            if i not in items or items[i]["author_id"] not in user["confirmed_author_ids"]:
                errors.append(f"{where}: 없거나 본인 작업이 아닌 근거 {i}")
            elif i not in user["registered_evidence_ids"] + added:
                errors.append(f"{where}: {user_id}가 등록하지 않은 근거 {i}")

    for d in expected["decisions"]:
        check_usable(d["id"], d["must_cite"], d["user_id"], d["trigger"])
        if set(d["must_cite"]) & set(d["must_not_claim"]):
            errors.append(f"{d['id']}: 인용할 근거와 금지 근거가 겹침")
        if d["trigger"].endswith(".md") and not (DATA / "jobs" / d["trigger"]).exists():
            errors.append(f"{d['id']}: 공고 파일 없음 {d['trigger']}")
    postings = load("jobs/requirements.json")["postings"]
    if set(postings) != {p.name for p in (DATA / "jobs").glob("*.md")}:
        errors.append("requirements.json과 공고 파일 목록이 다름")
    for name, requirements in postings.items():
        text = (DATA / "jobs" / name).read_text(encoding="utf-8")
        errors += [f"{name}/{r['requirement_id']}: 공고에 없는 문구" for r in requirements if r["text"] not in text]
        if len({r["requirement_id"] for r in requirements}) != len(requirements):
            errors.append(f"{name}: requirement_id 중복")
    for c in expected["posting_changes"]:
        before, after = ({r["requirement_id"]: r for r in postings[c[k]]} for k in ("from", "to"))
        changed = {i for i in before.keys() | after.keys() if before.get(i) != after.get(i)}
        if changed != set(c["changed_requirement_ids"]):
            errors.append(f"{c['from']} → {c['to']}: 바뀐 요건이 {sorted(changed)}와 다름")
    for name, matches in expected["requirement_map_for_A"].items():
        if [m["requirement_id"] for m in matches] != [r["requirement_id"] for r in postings[name]]:
            errors.append(f"{name}: 대조표와 공고의 요건이 다름")
        for m in matches:
            check_usable(f"{name}/{m['requirement_id']}", m["evidence_ids"], "A")
            if m["requirement_id"] == "ai-coding-tools":
                errors += [f"{name}/ai-coding-tools: {i}의 인용문에 AI 공동 작성 표시가 없음" for i in m["evidence_ids"]
                           if i in items and "Co-Authored-By: Claude" not in items[i]["excerpt"]]
            # 확인·일부는 근거가 있어야 하고, 미확인은 없어야 한다. 본인 진술은 본인 기록(til)만 가리킨다
            if m["status"] == "self_reported":
                if any(items.get(i, {}).get("kind") != "til" for i in m["evidence_ids"]):
                    errors.append(f"{name}/{m['requirement_id']}: 본인 진술이 본인 기록이 아닌 근거를 가리킴")
            elif bool(m["evidence_ids"]) != (m["status"] in ("confirmed", "partial")):
                errors.append(f"{name}/{m['requirement_id']}: 상태와 근거가 맞지 않음")
    pack = expected["pack_for_D9"]
    d9 = next(d for d in expected["decisions"] if d["id"] == "D9")
    if [m["requirement_id"] for m in pack["matches"]] != [r["requirement_id"] for r in postings["edu-ai-service-v1.md"]]:
        errors.append("pack_for_D9: 대조표와 공고의 요건이 다름")
    for part in (*pack["matches"], pack["sentence"], *pack["questions"]):
        check_usable("pack_for_D9", part["evidence_ids"], d9["user_id"], d9["trigger"])
    known = {r["requirement_id"] for rs in postings.values() for r in rs}
    for u in users.values():
        errors += [f"{u['user_id']}: 등록 자료 없음 {i}" for i in u["registered_evidence_ids"] if i not in items]
        errors += [f"{u['user_id']}: 없는 requirement_id {t}" for t in u["practice_done"] + u["document_done"] if t not in known]
    if [s["id"] for s in expected["scenarios"]] != [f"S{i:02d}" for i in range(1, 11)]:
        errors.append("시나리오 10개가 모두 있지 않음")
    errors += [f"{s['id']}: 사용자 없음" for s in expected["scenarios"] if s["user_id"] not in users]

    # 3. contracts 형식에 맞는가
    rows = [(contracts.Requirement, r) for rs in postings.values() for r in rs]
    rows += [(contracts.RequirementMatch, m) for ms in expected["requirement_map_for_A"].values() for m in ms]
    rows += [(contracts.Preparation, {k: u[k] for k in ("practice_done", "document_done")}) for u in users.values()]
    rows += [(contracts.Evidence, e) for e in items.values()] + [(contracts.PrepPack, pack)]
    for model, row in rows:
        try:
            model.model_validate(row)
        except ValueError as e:
            errors.append(f"contracts 형식 오류: {e}")
    for s in expected["scenarios"]:
        x = s["expect"]
        decisions = [x[k] for k in ("action", "action_before", "action_after") if k in x] + x.get("actions", [])
        approvals = [x[k] for k in ("approval", "v2_approval") if k in x]
        if not (set(decisions) <= {d.value for d in contracts.Decision}
                and set(approvals) <= {a.value for a in contracts.ApprovalStatus}):
            errors.append(f"{s['id']}: contracts에 없는 판단 또는 승인 값")
    print(f"contracts 형식 검사: {len(rows)}개 항목")

    # 4. 작성자 이름, 이메일, 키가 예제에 들어갔는가 (레포 주소에 있는 소유자 계정명은 제외)
    owners = {url.split("/")[-2] for url in evidence_file["repos"].values()}
    people = {x for name in evidence_file["repos"]
              for line in git(root / name, "log", "--all", "--format=%an%x09%ae").splitlines()
              for x in line.split("\t")} - owners
    for path in DATA.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            errors += [f"{path.name}: 작성자 정보 포함" for p in people if len(p) >= 2 and "://" not in p and p in text]
            # JSON의 줄바꿈(\n) 뒤 데코레이터(@router.post)는 이메일이 아니다
            if re.search(r"(?<!\\)[\w.+-]+@[\w-]+\.\w+|sk-[A-Za-z0-9]{10,}", text):
                errors.append(f"{path.name}: 이메일 또는 API 키 형태의 문자열 포함")

    print("\n".join(errors) if errors else f"통과: 근거 {len(items)}개, 사용자 {len(users)}명, "
          f"판단 {len(expected['decisions'])}개, 시나리오 {len(expected['scenarios'])}개")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(Path(sys.argv[1])))
