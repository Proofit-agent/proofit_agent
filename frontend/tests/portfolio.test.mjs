import assert from "node:assert/strict";
import test from "node:test";
import { basis, grouped, kinds, safeUrl } from "../src/lib/portfolio.mjs";

test("제안은 종류별로 정한 순서대로 묶고 빈 종류와 모르는 종류는 뺀다", () => {
  const groups = grouped([{ kind: "new_work" }, { kind: "lead" }, { kind: "new_work" }, { kind: "later" }]);
  assert.deepEqual(groups.map((g) => [g.label, g.items.length]), [["앞세울 작업물", 1], ["새로 만들 작업물", 2]]);
  assert.equal(Object.keys(kinds).length, 6);
});

test("제출용 포트폴리오가 없으면 등록하면 무엇이 더 보이는지 알린다", () => {
  assert.match(basis({ has_document: false }), /등록하면 빠뜨린 경험/);
  assert.doesNotMatch(basis({ has_document: true }), /등록하면/);
});

test("근거 링크는 https만 연다", () => {
  assert.equal(safeUrl("javascript:alert(1)"), null);
  assert.equal(safeUrl(null), null);
  assert.equal(safeUrl("https://github.com/a/b"), "https://github.com/a/b");
});
