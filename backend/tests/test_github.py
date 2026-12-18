"""GitHub 응답을 흉내 내 시험한다. 실제로 요청하지 않는다."""
import base64
import unittest
from datetime import datetime, timezone

import httpx

from backend.app.agents.experience import experience_agent
from backend.app.services.profiles import MemoryProfiles, Profile
from backend.app.tools.github import GitHub, GitHubError, authors, parse_link, readme_summary
from contracts import Event, EventType, hash_evidence

REPO = "https://github.com/team/app"
ME = {"id": 1, "login": "me"}


def commit(sha, message="feat: 청킹", account=None, email="me@example.com", name="나", parents=1, files=()):
    return {"sha": sha * 40, "author": account, "parents": [{}] * parents, "files": list(files),
            "commit": {"message": message, "author": {"name": name, "email": email}}}


class GitHubTest(unittest.TestCase):
    def client(self, routes, token=None):
        self.requests = []

        def handle(request):
            self.requests.append(request)
            answer = routes.get(request.url.path + (f"?page={p}" if (p := request.url.params.get("page")) else ""))
            if isinstance(answer, httpx.Response):
                return answer
            return httpx.Response(404) if answer is None else httpx.Response(200, json=answer)

        routes.setdefault("/repos/team/app", {"private": False, "full_name": "team/app"})
        return GitHub(token, httpx.MockTransport(handle))

    def one(self, data):
        client = self.client({f"/repos/team/app/commits/{data['sha']}": data})
        return client.evidence(parse_link(f"{REPO}/commit/{data['sha']}"))[0]

    def test_describe_prefers_description_then_readme(self):
        readme = "# Brother 기술지원 RAG Agent\n\n[![배지](x)](y)\n\n설명서를 근거로 답합니다. 두 번째 문장.\n"
        encoded = base64.b64encode(readme.encode()).decode()
        client = self.client({"/repos/team/app": {"private": False, "full_name": "team/app", "description": " 굿즈샵\n앱 "}})
        self.assertEqual(client.describe("team/app"), "굿즈샵 앱")
        client = self.client({"/repos/team/app": {"private": False, "full_name": "team/app", "description": None},
                              "/repos/team/app/readme": {"content": encoded, "encoding": "base64"}})
        self.assertEqual(client.describe("team/app"), "Brother 기술지원 RAG Agent. 설명서를 근거로 답합니다.")
        client = self.client({"/repos/team/app": {"private": False, "full_name": "team/app", "description": ""}})
        self.assertIsNone(client.describe("team/app"))  # README 없음(404)

    def test_readme_summary_skips_lists_and_code(self):
        self.assertEqual(readme_summary("```\ncode\n```\n- 목록\n| 표 |\n1. 순서\nAn app. More."), "An app.")
        self.assertEqual(readme_summary("# 제목만"), "제목만")
        self.assertIsNone(readme_summary("- 목록뿐"))

    def test_links(self):
        sha = "a" * 40
        for url, want in ((REPO, (None, None)), (f"{REPO}.git", (None, None)), (f" {REPO}/ ", (None, None)),
                          (f"{REPO}/commit/{sha}", (sha, None)), (f"{REPO}/commit/{sha}?diff=split#x", (sha, None)),
                          (f"{REPO}/pull/12", (None, 12)), (f"{REPO}/pull/12/files", (None, 12))):
            with self.subTest(url):
                link = parse_link(url)
                self.assertEqual((link.owner, link.name, link.sha, link.pull), ("team", "app", *want))
        for url in ("", "team/app", "http://github.com/team/app", "https://github.com/team", "https://evil.com/team/app",
                    "https://github.com.evil.com/team/app", "https://github.com@evil.com/team/app",
                    "https://github.com/team/..", f"{REPO}/../../user", f"{REPO}/issues/1", f"{REPO}/commit/main"):
            with self.subTest(url), self.assertRaises(GitHubError):
                parse_link(url)

    def test_authors_are_split_by_account_or_email(self):
        """이름이 같아도 이메일이 다르면 다른 작성자다. 이메일은 어디에도 남지 않는다."""
        client = self.client({"/repos/team/app/commits": [
            commit("a", account=ME), commit("b"), commit("c", email="ME@example.com"),
            commit("d", email="other@example.com"), commit("e", name="me@example.com"), commit("f", parents=2)]})
        commits = client.commits(parse_link(REPO))
        self.assertEqual([c.sha[0] for c in commits], list("abcde"))  # 병합 커밋은 뺀다
        found = authors(commits)
        self.assertEqual([a.commits for a in found], [3, 1, 1])
        self.assertEqual(commits[0].author_id, "github:1")
        self.assertEqual(commits[1].author_id, commits[2].author_id)
        self.assertNotIn("@", repr(commits) + repr(found))

    def test_unknown_author_is_never_mine(self):
        """S09: 계정과 이메일이 없으면 이름이 같아도 본인 근거가 되지 않는다. 등록부터 경험 분석까지 본다."""
        known = commit("a")
        data = [known, *(commit(sha, email=email) for sha, email in (("b", ""), ("c", "  "), ("d", None)))]
        routes = {f"/repos/team/app/commits/{d['sha']}": d for d in data}
        client = self.client({"/repos/team/app/commits": data, **routes})
        link = parse_link(REPO)
        commits = client.commits(link)
        self.assertEqual([c.author_id is None for c in commits], [False, True, True, True])
        found = authors(commits)
        self.assertEqual([(a.author_id, a.commits) for a in found], [(commits[0].author_id, 1)])

        profiles = MemoryProfiles()
        items = client.evidence(link, [c.sha for c in commits])
        profiles.put("s", "u", Profile(confirmed_author_ids=[a.author_id for a in found]))
        added = profiles.add_evidence("s", "u", items)
        event = Event(event_id="e", session_id="s", user_id="u", posting_id="p", posting_version=1,
                      type=EventType.EVIDENCE_ADDED, evidence_ids=added, evidence_hash=hash_evidence(items),
                      received_at=datetime.now(timezone.utc))
        mine = experience_agent(profiles)({"event": event})["evidence"]
        self.assertEqual([e.version for e in mine], [known["sha"]])

    def test_pull_request_uses_commit_author(self):
        """S09: 내가 올린 PR이어도 팀원이 쓴 커밋은 팀원 것이다."""
        client = self.client({"/repos/team/app/pulls/3/commits": [commit("a", account={"id": 2, "login": "mate"})]})
        self.assertEqual(client.commits(parse_link(f"{REPO}/pull/3"))[0].author_id, "github:2")

    def test_next_page(self):
        first = httpx.Response(200, json=[commit("a")], headers={
            "link": '<https://api.github.com/repos/team/app/commits?page=2>; rel="next"'})
        client = self.client({"/repos/team/app/commits": first, "/repos/team/app/commits?page=2": [commit("b")]})
        found = client.commits(parse_link(REPO))
        self.assertEqual(([c.sha[0] for c in found], found.more), (["a", "b"], False))

    def test_commits_over_limit_are_reported(self):
        """한도를 넘으면 오래된 커밋이 조용히 빠지지 않고, 더 있다고 알린다."""
        first = httpx.Response(200, json=[commit("a"), commit("b")], headers={
            "link": '<https://api.github.com/repos/team/app/commits?page=2>; rel="next"'})
        client = self.client({"/repos/team/app/commits": first, "/repos/team/app/commits?page=2": [commit("c")]})
        found = client.commits(parse_link(REPO), limit=2)
        self.assertEqual(([c.sha[0] for c in found], found.more), (["a", "b"], True))
        self.assertEqual(client.commits(parse_link(REPO), limit=3).more, False)

    def test_evidence_quotes_original_lines(self):
        patch = "@@ -1,2 +1,4 @@ def old():\n keep\n-gone\n+def split():\n+\n+    return 1\n@@ -9 +11,2 @@\n+tail\n end"
        item = self.one(commit("a", "feat: 청킹\n\n- 주제별로 나눔", ME, files=[
            {"filename": "chunk.py", "patch": patch}, {"filename": "logo.png"},
            {"filename": ".env.local", "patch": "@@ -0,0 +1 @@\n+KEY=1"},
            {"filename": "web/package-lock.json", "patch": "@@ -0,0 +1 @@\n+{}"}]))
        self.assertEqual(item.excerpt, "feat: 청킹\n- 주제별로 나눔\ndef split():\n    return 1\ntail")
        self.assertEqual(item.location, "커밋 메시지, chunk.py:2,4,11")
        self.assertEqual((item.version, item.title, item.author_id), ("a" * 40, "feat: 청킹", "github:1"))
        self.assertEqual(item.url, f"{REPO}/commit/{'a' * 40}")

    def test_email_is_removed(self):
        item = self.one(commit("a", "fix: 오류\n\nCo-Authored-By: Claude <bot@example.com>", files=[
            {"filename": "a.py", "patch": "@@ -0,0 +1,2 @@\n+ADMIN = 'boss@example.com'\n+x = 1"}]))
        self.assertEqual(item.excerpt, "fix: 오류\nCo-Authored-By: Claude\nx = 1")
        self.assertNotIn("@example", item.model_dump_json())

    def test_merge_commit_is_refused(self):
        with self.assertRaises(GitHubError):
            self.one(commit("a", parents=2))

    def test_private_repo_is_refused_even_with_token(self):
        client = self.client({"/repos/team/app": {"private": True, "full_name": "team/app"},
                              "/repos/team/app/commits": [commit("a")]}, token="test-token")
        with self.assertRaises(GitHubError):
            client.commits(parse_link(REPO))
        self.assertEqual(len(self.requests), 1)

    def test_errors_are_readable(self):
        limit = httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        for response, word in ((limit, "한도"), (httpx.Response(429), "한도"), (httpx.Response(404), "찾을 수"),
                               (httpx.Response(500), "500")):
            with self.subTest(word), self.assertRaisesRegex(GitHubError, word):
                self.client({"/repos/team/app": response}).commits(parse_link(REPO))


if __name__ == "__main__":
    unittest.main()
