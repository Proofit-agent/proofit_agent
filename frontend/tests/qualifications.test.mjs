import test from "node:test";
import assert from "node:assert/strict";
import { compared, resumeNotes, summary, guidance } from "../src/lib/qualifications.mjs";

test("필수 미달을 우대 점수로 상쇄하지 않는다", () => {
  const a = { gate: "unmet", required_total: 4, required_met: 3, preferred_percent: 100 };
  assert.equal(summary(a), "서류에 적힌 값이 필수 조건보다 낮음 · 필수 4개 중 3개 충족 · 우대 100%");
  assert.match(guidance(a, { ...a, preferred_percent: 50 }), /미달/);
});
test("빈 항목과 우대 0% 구분", () => {
  assert.equal(summary({ gate: "none", preferred_percent: null }), "필수 조건 미표기");
  assert.match(summary({ gate: "check", preferred_percent: 0 }), /추가 확인 필요 · 우대 0%/);
});

test("이력서를 고쳐 결과가 달라진 공고만 알리고 첫 비교와 같은 결과는 알리지 않는다", () => {
  const check = { gate: "check", required_total: 0, preferred_percent: null }, met = { ...check, gate: "met" };
  const row = (position, assessment, previous) => ({ company: "회사", position, assessment, previous });
  const rows = [row("가", met, check), row("나", met, null), row("다", met, { ...met }), row("라", null, null)];
  const notes = resumeNotes(rows);
  assert.equal(notes.length, 1);
  assert.match(notes[0], /회사 · 가[^]*이전: 추가 확인 필요[^]*지금: 필수 조건 충족/);
  assert.equal(compared(rows), false);
  assert.equal(compared([...rows.slice(0, 3), { paused: true }]), true);
});

test("비교가 끝난 공고부터 한 번씩만 알리고 늦게 끝난 공고는 그때 알린다", () => {
  const check = { gate: "check", required_total: 0, preferred_percent: null }, met = { ...check, gate: "met" };
  const row = (posting_id, assessment) => ({ posting_id, company: "회사", position: posting_id, assessment, previous: assessment && check });
  const seen = new Set();
  assert.equal(resumeNotes([row("가", met), row("나", null)], seen).length, 1);
  assert.deepEqual(resumeNotes([row("가", met), row("나", null)], seen), []);
  const late = resumeNotes([row("가", met), row("나", met)], seen);
  assert.equal(late.length, 1);
  assert.match(late[0], /회사 · 나/);
});
