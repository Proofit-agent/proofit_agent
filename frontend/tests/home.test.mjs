import test from "node:test";
import assert from "node:assert/strict";
import { deadlines, homeRows, reviewNotice, staleAlert, weekOf, worthTelling } from "../src/lib/home.mjs";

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

test("연결을 해제해 지금 판단이나 충족률이 달라지면 옛 알림으로 본다", () => {
  const alert = { version: 2, decision: "ACTION", changes: { decision_after: "ACTION", coverage: { required: { before: 33, after: 67 } } } };
  const now = (decision, required, version = 2) => ({ posting: { version }, response: { decision }, coverage: { required } });
  assert.equal(staleAlert(alert, now("ACTION", 67)), false);
  assert.equal(staleAlert(alert, now("SILENT", 67)), false);
  assert.equal(staleAlert(alert, now("HOLD", 67)), true);
  assert.equal(staleAlert(alert, now("SILENT", 0)), true);
  assert.equal(staleAlert(alert, now("ACTION", 67, 3)), true);
  assert.equal(staleAlert({ version: 1, decision: "HOLD" }, { posting: { version: 1 }, response: null, coverage: null }), false);
});

test("지금과 다른 옛 알림과 이미 대화에 있는 결과는 채팅에 알리지 않는다", () => {
  const alert = { posting_id: "a", version: 2, decision: "ACTION" };
  const now = (decision, version = 2, text = "") => ({ posting: { posting_id: "a", version }, response: { decision, text }, coverage: null });
  assert.equal(worthTelling(alert, now("ACTION"), []), true);
  assert.equal(worthTelling(alert, now("HOLD"), []), false); // 작업물 연결 해제
  assert.equal(worthTelling(alert, now("ACTION", 3), []), false); // 공고 버전 변경
  assert.equal(worthTelling(alert, now("ACTION"), [{ data: now("ACTION") }]), false);
  assert.equal(worthTelling(alert, now("ACTION"), [{ data: now("ACTION", 2, "이전 결과") }]), true);
  const other = { ...now("ACTION"), posting: { posting_id: "b", version: 2 } };
  assert.equal(worthTelling(alert, now("ACTION"), [{ note: "안내" }, { data: other }]), true);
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
