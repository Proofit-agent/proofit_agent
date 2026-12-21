import test from "node:test";
import assert from "node:assert/strict";
import { summary, guidance } from "../src/lib/qualifications.mjs";

test("필수 미달을 우대 점수로 상쇄하지 않는다", () => {
  const a = { gate: "unmet", required_total: 4, required_met: 3, preferred_percent: 100 };
  assert.equal(summary(a), "서류에 적힌 값이 필수 조건보다 낮음 · 필수 4개 중 3개 충족 · 우대 100%");
  assert.match(guidance(a, { ...a, preferred_percent: 50 }), /미달/);
});
test("빈 항목과 우대 0% 구분", () => {
  assert.equal(summary({ gate: "none", preferred_percent: null }), "필수 조건 미표기");
  assert.match(summary({ gate: "check", preferred_percent: 0 }), /추가 확인 필요 · 우대 0%/);
});
