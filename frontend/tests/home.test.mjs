import test from "node:test";
import assert from "node:assert/strict";
import { deadlines, homeRows, reviewNotice, weekOf } from "../src/lib/home.mjs";

test("같은 공고의 최신 알림만 해당 버전에 표시한다", () => {
  const a = { posting_id: "a", version: 2 };
  const b = { posting_id: "b", version: 1 };
  const update = { ...a, id: 3 };
  const posts = [b, a];
  const rows = homeRows(posts, [update, { ...a, id: 1 }, { ...b, id: 4, version: 2 }]);
  assert.deepEqual(rows, [{post:a, alert:update}, {post:b, alert:null}]);
  assert.deepEqual(posts, [b, a]);
  assert.deepEqual(homeRows([], [update]), []);
});

test("재평가 결과가 있을 때와 없을 때 안내가 다르다", () => {
  assert.match(reviewNotice(2), /공고 2개를 다시 검토했어요/);
  assert.match(reviewNotice(0), /다시 검토할 공고가 없어요/);
});

test("이번 주는 연도가 달라져도 월요일부터 일요일까지다", () => {
  const week = weekOf(new Date(2027, 0, 3));
  assert.equal(week.length, 7);
  assert.equal(week[0].getFullYear(), 2026);
  assert.equal(week[0].getDay(), 1);
  assert.equal(week.at(-1).getDay(), 0);
});

test("브라우저 현지 날짜에 맞는 마감만 시간순으로 표시한다", () => {
  const date = new Date(2026, 11, 22);
  const item = hour => ({deadline: new Date(2026, 11, 22, hour).toISOString()});
  assert.deepEqual(deadlines([item(23), {}, item(24), item(0), {deadline:null}], date), [item(0),item(23)]);
});
