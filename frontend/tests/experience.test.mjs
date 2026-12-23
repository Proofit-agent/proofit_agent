import assert from "node:assert/strict";
import test from "node:test";
import { cardInfo, uniqueWorks } from "../src/lib/experience.mjs";

const commit = {
  evidence_id: "e1", version: "abcdef1234", kind: "commit", author_id: "me", title: "설문 집계",
  excerpt: "집계", location: "src/a.py:3-9", url: "https://github.com/o/r/commit/abcdef1234", proof: "verified",
  links: [{ posting_id: "p", requirement_id: "r", requirement: "분석", company: "가상", status: "partial" }],
};

test("커밋 카드는 저장소·SHA·파일·링크·증빙·요건을 보인다", () => {
  const card = cardInfo(commit);
  assert.deepEqual(card.place, [["저장소", "o/r"], ["커밋", "abcdef1"], ["파일·줄", "src/a.py:3-9"]]);
  assert.equal(card.proof, "자료 확인");
  assert.equal(card.url, commit.url);
  assert.equal(card.links.length, 1);
});

test("TIL은 본인 진술과 문단, 모르는 상태는 미확인", () => {
  const til = cardInfo({ ...commit, kind: "til", proof: "stated", location: "2문단", url: null, links: [] });
  assert.deepEqual([til.proof, til.place, til.url], ["본인 진술", [["TIL 문단", "2문단"]], null]);
  assert.equal(cardInfo({ ...commit, proof: undefined }).proof, "미확인");
});

test("파일로 등록한 자료만 파일 카드로 보인다", () => {
  const file = (kind, title) => cardInfo({ ...commit, kind, title }).file;
  assert.deepEqual([file("til", "포트폴리오.pdf"), file("til", "blog.example.com"), file("commit", "Update README.md")], [true, false, false]);
});

test("S08: 같은 근거를 다시 받아도 카드는 한 장", () => {
  assert.equal(uniqueWorks([commit, { ...commit }]).length, 1);
});
