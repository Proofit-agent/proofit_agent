"""임시 저장소 두 개(나, 팀원)와 원격을 만들어 실제 git push로 하네스를 확인한다."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


class HarnessTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.run_git(self.tmp, "init", "-q", "--bare", "-b", "main", "remote.git")
        self.me = self.clone("me")
        for d in ("scripts", ".githooks"):
            (self.me / d).mkdir()
        shutil.copy(ROOT / "scripts/harness.py", self.me / "scripts")
        shutil.copy(ROOT / ".githooks/pre-push", self.me / ".githooks")
        os.chmod(self.me / ".githooks/pre-push", 0o755)
        self.write(self.me, "app/a.py", 10)
        self.run_git(self.me, "switch", "-q", "-c", "main")
        self.commit(self.me)
        self.run_git(self.me, "update-index", "--chmod=+x", ".githooks/pre-push")
        self.run_git(self.me, "commit", "-q", "--allow-empty", "-m", "chmod")
        self.run_git(self.me, "branch", "develop")
        self.run_git(self.me, "push", "-q", "origin", "main", "develop")  # 첫 push는 통과해야 한다
        self.run_git(self.me, "switch", "-q", "develop")
        self.mate = self.clone("mate")
        self.run_git(self.mate, "switch", "-q", "develop")

    def run_git(self, cwd, *args, ok=True):
        r = subprocess.run(["git", *args], cwd=cwd, env=ENV, capture_output=True, encoding="utf-8")
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def clone(self, name):
        path = self.tmp / name
        self.run_git(self.tmp, "clone", "-q", "remote.git", name)
        for k, v in {"user.name": name, "user.email": f"{name}@example.com",
                     "core.hooksPath": ".githooks", "core.autocrlf": "false"}.items():
            self.run_git(path, "config", k, v)
        return path

    def write(self, repo, path, lines):
        f = repo / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("".join(f"{repo.name} {i}\n" for i in range(lines)), encoding="utf-8")

    def commit(self, repo):
        self.run_git(repo, "add", "-A")
        self.run_git(repo, "commit", "-q", "-m", "작업")

    def push(self, repo, *args):
        return self.run_git(repo, "push", "origin", *(args or ("develop",)), ok=False)

    def assertBlocked(self, result, text):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(text, result.stderr)

    def test_small_change_goes_straight_to_develop(self):
        self.write(self.me, "app/b.py", 20)
        self.commit(self.me)
        r = self.push(self.me)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_long_document_is_fast(self):
        self.write(self.me, "docs/회의록.md", 500)
        self.commit(self.me)
        r = self.push(self.me)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_large_change_needs_pr_and_advice_works(self):
        self.write(self.me, "app/big.py", 151)
        self.commit(self.me)
        self.assertBlocked(self.push(self.me), "변경 151줄")
        self.run_git(self.me, "switch", "-q", "-c", "feat/1-big")
        self.run_git(self.me, "branch", "-f", "develop", "origin/develop")
        self.run_git(self.me, "push", "-u", "origin", "HEAD")

    def test_many_files_need_pr(self):
        for i in range(6):
            self.write(self.me, f"app/f{i}.py", 1)
        self.commit(self.me)
        self.assertBlocked(self.push(self.me), "파일 6개")

    def test_small_change_to_shared_files_needs_pr(self):
        for path in ("backend/app/state.py", "data/examples/expected.json", "AGENTS.md", "Dockerfile"):
            with self.subTest(path):
                self.write(self.me, path, 1)
                self.commit(self.me)
                self.assertBlocked(self.push(self.me), path)
                self.run_git(self.me, "reset", "-q", "--hard", "origin/develop")

    def test_overlap_with_teammate_branch(self):
        self.run_git(self.mate, "switch", "-q", "-c", "feat/2-mate")
        self.write(self.mate, "app/a.py", 12)
        self.commit(self.mate)
        self.run_git(self.mate, "push", "-q", "origin", "HEAD")
        self.write(self.me, "app/a.py", 11)  # 커밋 전에도 check에 보여야 한다
        r = subprocess.run(["git", "-c", "alias.h=!python scripts/harness.py check || python3 scripts/harness.py check",
                            "h"], cwd=self.me, env=ENV, capture_output=True, encoding="utf-8")
        self.assertIn("겹침! origin/feat/2-mate (mate): app/a.py", r.stdout)
        self.commit(self.me)
        self.assertBlocked(self.push(self.me), "겹침!")
        # 팀원 브랜치를 병합·삭제하면 겹침이 사라진다
        self.run_git(self.mate, "push", "-q", "origin", "--delete", "feat/2-mate")
        r = self.push(self.me)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_outdated_develop_is_told_to_pull(self):
        self.write(self.mate, "app/c.py", 1)
        self.commit(self.mate)
        self.run_git(self.mate, "push", "-q", "origin", "develop")
        self.write(self.me, "app/d.py", 1)
        self.commit(self.me)
        self.assertBlocked(self.push(self.me), "git pull --rebase")
        self.assertBlocked(self.push(self.me, "--force", "develop"), "git pull --rebase")
        self.run_git(self.me, "pull", "-q", "--rebase", "origin", "develop")
        r = self.push(self.me)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_main_and_deletion_are_blocked(self):
        self.write(self.me, "app/e.py", 1)
        self.commit(self.me)
        self.assertBlocked(self.push(self.me, "HEAD:main"), "main에는 직접")
        self.assertBlocked(self.push(self.me, "--delete", "develop"), "삭제할 수 없습니다")


if __name__ == "__main__":
    unittest.main()
