import test from "node:test";
import assert from "node:assert/strict";
import { preferences, proof } from "../src/lib/preferences.mjs";

function form(positions) {
  return new Map(Object.entries({ positions, locations: "서울, 부산", employment: "", seniority: "" }));
}

test("여러 직군과 전각 쉼표, 빈 선택 항목", () => {
  assert.deepEqual(preferences(form(" 영업， 브랜드   마케팅, ")), {
    positions: ["영업", "브랜드 마케팅"], locations: ["서울", "부산"], seniority: [], employment: [],
  });
});

test("빈 직무와 범위를 벗어난 입력은 제출하지 않는다", () => {
  for (const value of [" , ", "1,2,3,4,5,6,7", "가".repeat(61)]) assert.throws(() => preferences(form(value)));
});

test("근거 미확인과 본인 진술을 구분한다", () => {
  assert.match(proof.unverified, /등록 자료/);
  assert.match(proof.self_reported, /진술/);
});
