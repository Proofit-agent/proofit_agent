import assert from "node:assert/strict";
import test from "node:test";
import { basis, grouped, kinds, ordered, safeUrl, shows, versionNote } from "../src/lib/portfolio.mjs";

test("제안은 종류별로 정한 순서대로 묶고 빈 종류와 모르는 종류는 뺀다", () => {
  const groups = grouped([{ kind: "new_work" }, { kind: "lead" }, { kind: "new_work" }, { kind: "later" }]);
  assert.deepEqual(groups.map((g) => [g.label, g.items.length]), [["앞세울 작업물", 1], ["새로 만들 작업물", 2]]);
  assert.equal(Object.keys(kinds).length, 6);
});

test("링크나 파일이 없으면 등록하면 무엇이 더 보이는지 알린다", () => {
  assert.match(basis({ has_document: false, order: [{}] }), /등록하면 빠뜨린 경험/);
  assert.match(basis({ has_document: false, order: [] }), /본인 작업을 찾지 못했어요/);
  assert.doesNotMatch(basis({ has_document: true }), /등록하면/);
});

test("메시지의 공고와 제안의 공고 버전이 다르면 알린다", () => {
  assert.equal(versionNote({ version: 2 }, { posting_version: 2 }), "");
  assert.match(versionNote({ version: 1 }, { posting_version: 2 }), /v1.*최신 공고 v2/);
});

test("근거 링크는 https만 연다", () => {
  assert.equal(safeUrl("javascript:alert(1)"), null);
  assert.equal(safeUrl(null), null);
  assert.equal(safeUrl("https://github.com/a/b"), "https://github.com/a/b");
});

test("맞는 요건이 있는 작업물만 받은 순서대로 앞에 두고 나머지는 뒤로 모은다", () => {
  const work = (title, ...requirements) => ({ title, requirements });
  const rag = { text: "RAG 구축", level: "required", status: "confirmed" };
  const { front, back } = ordered([work("b", rag), work("a", rag), work("c")]);
  assert.deepEqual([front.map((w) => w.title), back.map((w) => w.title)], [["b", "a"], ["c"]]);
  assert.deepEqual(shows(front[0]), ["RAG 구축 (필수 · 자료 확인)"]);
  assert.deepEqual(ordered(undefined), { front: [], back: [], waiting: [] });
});

test("아직 비교하지 않은 작업물은 뒤로 둘 것과 나눈다", () => {
  const { back, waiting } = ordered([{ title: "맞지 않음", requirements: [], compared: true },
    { title: "새 파일", requirements: [], compared: false }]);
  assert.deepEqual([back.map((w) => w.title), waiting.map((w) => w.title)], [["맞지 않음"], ["새 파일"]]);
});
