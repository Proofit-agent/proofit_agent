import assert from "node:assert/strict";
import test from "node:test";
import { alertLookups } from "../src/lib/alert-lookup.mjs";

const alerts = [{ id: 1, posting_id: "fast" }, { id: 2, posting_id: "slow" }];
const ids = (taken) => taken.map(({ alert }) => alert.id);
const tick = () => new Promise((resolve) => setImmediate(resolve));

// 공고별 응답 시점을 직접 정한다
function setup(t) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const calls = [], pending = {};
  let flushed = 0;
  const lookups = alertLookups((id) => {
    calls.push(id);
    return new Promise((resolve, reject) => { pending[id] = { resolve, reject }; });
  }, () => flushed++);
  return { lookups, calls, pending, flushed: () => flushed };
}

test("느린 공고가 있어도 끝난 공고부터 한 번씩 돌려주고 같은 알림은 다시 조회하지 않는다", async (t) => {
  const { lookups, calls, pending, flushed } = setup(t);
  assert.deepEqual(lookups.take(alerts), []);
  pending.fast.resolve("fast 대화");
  await tick();
  assert.equal(flushed(), 0);
  t.mock.timers.tick(1000);
  assert.equal(flushed(), 1);
  // 알림 목록이 여러 번 갱신돼도 진행 중인 조회를 이어 쓴다
  assert.deepEqual(lookups.take([...alerts]), [{ alert: alerts[0], current: "fast 대화" }]);
  for (let i = 0; i < 5; i++) assert.deepEqual(lookups.take([alerts[1]]), []);
  assert.deepEqual(calls, ["fast", "slow"]);
  pending.slow.resolve("slow 대화");
  await tick();
  assert.equal(flushed(), 2);
  assert.deepEqual(ids(lookups.take([alerts[1]])), [2]);
});

test("모두 끝나면 기다리지 않고 한 번에 묶어 돌려준다", async (t) => {
  const { lookups, pending, flushed } = setup(t);
  lookups.take(alerts);
  pending.fast.resolve({});
  pending.slow.resolve({});
  await tick();
  assert.equal(flushed(), 1);
  assert.deepEqual(ids(lookups.take(alerts)), [1, 2]);
});

test("조회에 실패하면 다음에 다시 조회하고, 없는 공고는 끝난 것으로 본다", async (t) => {
  const { lookups, calls, pending, flushed } = setup(t);
  lookups.take([alerts[1]]);
  pending.slow.reject({ status: 503 });
  await tick();
  assert.equal(flushed(), 0);
  assert.deepEqual(lookups.take([alerts[1]]), []);
  assert.deepEqual(calls, ["slow", "slow"]);
  pending.slow.reject({ status: 404 });
  await tick();
  assert.deepEqual(lookups.take([alerts[1]]), [{ alert: alerts[1], current: null }]);
});

test("비운 뒤에 온 응답은 쓰지 않는다", async (t) => {
  const { lookups, pending, flushed } = setup(t);
  lookups.take([alerts[0]]);
  const old = pending.fast;
  lookups.clear();
  lookups.take([alerts[0]]);
  old.resolve("옛 대화");
  await tick();
  assert.equal(flushed(), 0);
  pending.fast.resolve("지금 대화");
  await tick();
  assert.equal(lookups.take([alerts[0]])[0].current, "지금 대화");
});
