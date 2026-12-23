import test from "node:test";
import assert from "node:assert/strict";
import { choiceName, choices, fields, groupsFor, MAX_TERMS, preferences, proof } from "../src/lib/preferences.mjs";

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

test("고른 값과 직접 적은 값은 드롭박스에 남고 표시 이름은 바꿔 보인다", () => {
  assert.deepEqual(groupsFor("positions", ["백엔드", "퍼포먼스 마케터"]).at(-1), ["직접 추가", [["퍼포먼스 마케터", "퍼포먼스 마케터"]]]);
  assert.equal(groupsFor("locations", ["서울"]).length, 1);
  assert.deepEqual(groupsFor("employment", ["전일제"]).at(-1), ["직접 추가", [["전일제", "전일제"]]]);
  assert.equal(choiceName("positions", "데브옵스"), "인프라·DevOps");
  assert.equal(choiceName("positions", "퍼포먼스 마케터"), "퍼포먼스 마케터");
});

test("드롭박스 값은 서버가 저장하는 형식과 같다", () => {
  for (const [key] of fields) {
    const values = choices[key].flatMap(([, options]) => options.map(([value]) => value));
    assert.equal(new Set(values).size, values.length);
    for (const value of values) assert.equal(value, value.normalize("NFKC").toLowerCase().trim());
    const form = new Map(fields.map(([k]) => [k, k === "positions" ? "백엔드" : ""])).set(key, values.slice(0, MAX_TERMS).join(","));
    assert.deepEqual(preferences(form)[key], values.slice(0, MAX_TERMS));
  }
});

test("근거 미확인과 본인 진술을 구분한다", () => {
  assert.match(proof.unverified, /등록 자료/);
  assert.match(proof.self_reported, /진술/);
});
