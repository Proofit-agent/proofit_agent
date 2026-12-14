"""작업 등급 판정: 바로 develop에 올려도 되는지(빠른 작업), PR이 필요한지(중요 작업) 알려준다.

사용: python scripts/harness.py check      지금까지의 변경을 판정 (커밋 전 변경 포함)
      python scripts/harness.py pre-push   git 훅 전용 (.githooks/pre-push가 호출)
"""
import subprocess
import sys
from fnmatch import fnmatch

# ---- 팀이 조정하는 기준 ----
MAX_LINES = 150  # 추가+삭제 줄 수
MAX_FILES = 5

# 크기와 상관없이 PR이 필요한 파일. 둘이 같이 쓰거나, 틀리면 서비스 동작이 바뀌는 것들이다.
# *는 /도 포함한다. 앞에 폴더가 있어도 걸리도록 경로 앞에 /를 붙여 비교한다.
IMPORTANT = {
    "상태·API·DB 구조": ["*/contracts/*", "*/migrations/*", "*/schema.*", "*/schemas.*", "*/schemas/*",
                     "*/models.py", "*/models/*", "*/state.py"],
    "판단·승인 흐름": ["*/graph.py", "*/graph/*", "*approval*"],
    "예제 데이터와 정답지": ["/data/examples/*", "/evals/datasets/*"],
    "배포·CI": ["/.github/*", "*/dockerfile*", "*/docker-compose*", "*/compose.y*ml"],
    "하네스 규칙": ["/agents.md", "/claude.md", "/.githooks/*", "/scripts/harness.py"],
}

# 줄 수와 파일 수를 셀 때 빼는 파일 (위 IMPORTANT에는 그대로 걸린다)
NOT_COUNTED = ["*.md", "*/package-lock.json", "*/pnpm-lock.yaml", "*/yarn.lock", "*/uv.lock", "*/poetry.lock"]
# ---------------------------

BASE = "origin/develop"
PROTECTED = ("refs/heads/main", "refs/heads/develop")


class GitError(Exception):
    pass


def git(*args: str) -> str:
    r = subprocess.run(["git", *args], capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise GitError(r.stderr.strip())
    return r.stdout


def exists(rev: str) -> bool:
    try:
        git("rev-parse", "--verify", "--quiet", rev + "^{commit}")
        return True
    except GitError:
        return False


def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch("/" + path.lower(), p) for p in patterns)


def numstat(*revs: str) -> dict[str, int]:
    """파일별 바뀐 줄 수. 이름 변경은 삭제+추가로 본다."""
    changes = {}
    for row in git("diff", "--numstat", "--no-renames", "-z", *revs).split("\0"):
        if row:
            added, deleted, path = row.split("\t", 2)
            changes[path] = sum(int(n) for n in (added, deleted) if n != "-")  # 바이너리는 "-"
    return changes


def names(*args: str) -> set[str]:
    return {p for p in git(*args, "-z").split("\0") if p}


def reasons_for_pr(changes: dict[str, int]) -> list[str]:
    reasons = []
    for label, patterns in IMPORTANT.items():
        hit = sorted(p for p in changes if matches(p, patterns))
        if hit:
            reasons.append(f"{label}: {', '.join(hit[:3])}{f' 외 {len(hit) - 3}개' if len(hit) > 3 else ''}")
    counted = {p: n for p, n in changes.items() if not matches(p, NOT_COUNTED)}
    if sum(counted.values()) > MAX_LINES:
        reasons.append(f"변경 {sum(counted.values())}줄 (기준 {MAX_LINES}줄)")
    if len(counted) > MAX_FILES:
        reasons.append(f"파일 {len(counted)}개 (기준 {MAX_FILES}개)")
    return reasons


def overlaps(paths: set[str], my_branch: str) -> list[str]:
    """아직 병합되지 않은 다른 원격 브랜치가 같은 파일을 고치고 있는지 찾는다."""
    found = []
    skip = {BASE, "origin/main", "origin/HEAD", "origin", f"origin/{my_branch}"}
    for line in git("for-each-ref", "--format=%(refname:short)%09%(authorname)", "refs/remotes/origin").splitlines():
        ref, author = line.split("\t", 1)
        if ref in skip:
            continue
        try:
            fork = git("merge-base", BASE, ref).strip()
        except GitError:
            continue  # 공통 조상이 없는 브랜치
        theirs = names("diff", "--name-only", "--no-renames", fork, ref)
        still_open = names("diff", "--name-only", "--no-renames", BASE, ref)  # 이미 반영된 파일은 제외
        hit = sorted(paths & theirs & still_open)
        if hit:
            found.append(f"{ref} ({author}): {', '.join(hit[:5])}")
    return found


def fetch() -> None:
    try:
        git("fetch", "--quiet", "--prune", "origin")
    except GitError as e:
        print(f"[하네스] 원격을 확인하지 못해 마지막으로 받은 정보로 판정합니다: {e}", file=sys.stderr)


def check() -> int:
    fetch()
    if not exists(BASE):
        print(f"{BASE}가 없습니다. 첫 커밋과 develop 브랜치를 먼저 올리세요.")
        return 1
    root = git("rev-parse", "--show-toplevel").strip()
    changes = numstat(git("merge-base", BASE, "HEAD").strip())
    for path in names("-C", root, "ls-files", "--others", "--exclude-standard"):
        with open(f"{root}/{path}", "rb") as f:
            changes[path] = sum(1 for _ in f)
    if not changes:
        print("변경 없음")
        return 0

    reasons = reasons_for_pr(changes)
    overlap = overlaps(set(changes), git("branch", "--show-current").strip())
    print("중요 작업: 이슈 → 브랜치 → PR" if reasons or overlap else "빠른 작업: develop에 바로 올려도 됩니다")
    for r in reasons:
        print(f"  - {r}")
    for o in overlap:
        print(f"  - 겹침! {o}")
    return 0


def pre_push() -> int:
    problems = []
    fetched = False
    for line in sys.stdin.read().splitlines():
        _, local, target, remote = line.split()
        if target not in PROTECTED:
            continue  # 작업 브랜치는 자유롭게 올린다
        name = target.removeprefix("refs/heads/")
        if not local.strip("0"):
            problems.append(f"{name} 브랜치는 삭제할 수 없습니다.")
            continue
        if not remote.strip("0"):
            continue  # 저장소를 처음 만들 때
        if name == "main":
            problems.append("main에는 직접 올릴 수 없습니다. develop에서 PR을 만드세요.")
            continue
        if not fetched:
            fetch()
            fetched = True
        if not exists(remote) or git("merge-base", remote, local).strip() != remote:
            problems.append("develop이 앞서 있습니다. git pull --rebase origin develop 후 다시 올리세요.")
            continue
        changes = numstat(remote, local)
        reasons = reasons_for_pr(changes) + [f"겹침! {o}" for o in overlaps(set(changes), "develop")]
        if reasons:
            problems.append("중요 작업이라 PR이 필요합니다.\n" + "\n".join(f"  - {r}" for r in reasons) + "\n"
                            "  커밋은 그대로 두고 브랜치로 옮기세요:\n"
                            "    git switch -c feat/이슈번호-이름\n"
                            "    git branch -f develop origin/develop\n"
                            "    git push -u origin HEAD")
    for p in problems:
        print(f"[하네스] {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    commands = {"check": check, "pre-push": pre_push}
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    sys.exit(commands[sys.argv[1]]())
