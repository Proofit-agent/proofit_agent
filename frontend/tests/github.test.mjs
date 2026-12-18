import assert from "node:assert/strict";
import test from "node:test";
import { githubRequest, isProfile, previewGithub } from "../src/lib/github.mjs";

const form = (values) => ({ getAll: (name) => values[name] || [] });

test("프로필 주소와 계정 이름은 프로필로, 저장소·커밋 주소는 기존 경로로 본다", () => {
  for (const text of ["https://github.com/me", "github.com/me/", " http://www.github.com/me?tab=repositories ", "me", "@me"])
    assert.equal(isProfile(text), true, text);
  for (const text of ["https://github.com/team/app", "https://github.com/team/app/commit/abc1234", "https://gitlab.com/me", "-me", ""])
    assert.equal(isProfile(text), false, text);
});

test("미리보기는 입력에 맞는 API를 부른다", async () => {
  const calls = [];
  const api = async (path, method, body) => (calls.push([path, method, body]), { ok: path });
  assert.deepEqual(await previewGithub(api, "/w", " github.com/me "), { profile: { ok: "/w/github/profile/preview" } });
  await previewGithub(api, "/w", "https://github.com/team/app");
  assert.deepEqual(calls, [
    ["/w/github/profile/preview", "POST", { url: "github.com/me" }],
    ["/w/github/preview", "POST", { url: "https://github.com/team/app" }],
  ]);
});

test("등록 요청은 고른 저장소나 작성자를 담고, 고른 것이 없으면 null이다", () => {
  const profile = { profile: { login: "me", repos: [] } };
  assert.deepEqual(githubRequest(profile, "me", form({ repos: ["org/app"] })),
    { path: "/github/profile", body: { url: "me", repos: ["org/app"] }, label: "@me" });
  assert.equal(githubRequest(profile, "me", form({})), null);
  const repo = { repo: "team/app", authors: [] };
  assert.deepEqual(githubRequest(repo, "u", form({ authors: ["github:1"] })),
    { path: "/github", body: { url: "u", author_ids: ["github:1"] }, label: "team/app" });
  assert.equal(githubRequest(repo, "u", form({})), null);
});
