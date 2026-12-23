import test from "node:test";
import assert from "node:assert/strict";
import { canShowNews, newsTitle, visibleNews } from "../src/lib/recommendation-news.mjs";

test("면접 선택과 진행 중에는 새 추천을 미루고 홈으로 돌아오면 보여 준다", () => {
  for (const last of [{ choose: true }, { interview: {} }, { workInterview: true }]) {
    assert.equal(canShowNews(false, last), false);
    assert.equal(canShowNews(true, last), true);
  }
  assert.equal(canShowNews(false, { note: "답변" }), true);
});

test("조회 후 저장한 공고와 마감 정각인 공고도 제외한다", () => {
  const deadline = "2026-12-21T12:00:00Z";
  const items = [{ posting_id: "a" }, { posting_id: "b", deadline }, { posting_id: "c" }];
  assert.deepEqual(visibleNews(items, [items[0]], Date.parse(deadline)), [items[2]]);
});

test("첫 분석 대기를 새 추천 건수와 구분하고 완료 후에는 저장 목록만 남긴다", () => {
  const pending = { posting_id: "saved", pending: true };
  const job = { posting_id: "new" };
  assert.match(newsTitle([pending]), /분석이 아직/);
  assert.equal(newsTitle([pending, job]), "분석 대기 1건 · 새 맞춤 공고 1건");
  assert.match(newsTitle(visibleNews([pending, job], [pending])), /새 공고 1건/);
});
