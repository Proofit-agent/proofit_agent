import test from "node:test";
import assert from "node:assert/strict";
import { diagnose } from "../src/lib/diagnosis.mjs";

const posting = { posting_id: "p1", version: 1 };
const fail = (status, message = "안내") => Object.assign(Error(message), { status });

function server({ body = "주문 API 개발", list = [{}], document = null, resume = { edits: [] }, portfolio = { order: [] } } = {}) {
  const calls = [];
  const give = (value) => { if (value instanceof Error) throw value; return value; };
  return { calls, api: async (path, method = "GET", data) => {
    if (method === "POST") calls.push([path, data]);
    if (path === "/me/resume") return { body };
    if (path.endsWith("/works")) return list;
    if (path.endsWith("/works/portfolio")) return document;
    return give(path.endsWith("/resume-review") ? resume : portfolio);
  } };
}

test("버튼 하나로 저장한 이력서와 포트폴리오를 함께 진단한다", async () => {
  const { api, calls } = server();
  assert.deepEqual(await diagnose(api, posting), { posting, resume: { data: { edits: [] } }, portfolio: { data: { order: [] } } });
  assert.deepEqual(calls, [["/conversations/guest/p1/resume-review", { resume: "주문 API 개발" }],
    ["/conversations/guest/p1/portfolio-review", undefined]]);
});

test("등록하지 않은 쪽은 모델을 부르지 않고 비워 둔다", async () => {
  for (const [state, resume, portfolio, count] of [
    [{ body: "  " }, false, true, 1], [{ list: [] }, true, false, 1], [{ body: "", list: [] }, false, false, 0],
    [{ body: "", list: [], document: {} }, false, true, 1],
  ]) {
    const { api, calls } = server(state);
    const result = await diagnose(api, posting);
    assert.deepEqual([!!result.resume, !!result.portfolio, calls.length], [resume, portfolio, count]);
  }
});

test("한쪽이 실패해도 끝난 쪽은 남기고, 시간 초과는 다시 시도하라고 안내한다", async () => {
  const result = await diagnose(server({ portfolio: fail(504, "요청을 처리하지 못했습니다.") }).api, posting);
  assert.ok(result.resume.data);
  assert.match(result.portfolio.error, /^포트폴리오 진단을 끝내지 못했어요/);
  assert.equal((await diagnose(server({ portfolio: fail(409, "아직 판단이 끝나지 않았어요.") }).api, posting)).portfolio.error,
    "아직 판단이 끝나지 않았어요.");
  assert.match((await diagnose(server({ resume: Error("Failed to fetch") }).api, posting)).resume.error, /^이력서 진단을/);
});

test("실패한 쪽만 다시 진단하고 끝난 쪽은 모델을 다시 부르지 않는다", async () => {
  const { api, calls } = server();
  assert.deepEqual(await diagnose(api, posting, "portfolio"), { posting, portfolio: { data: { order: [] } } });
  assert.deepEqual(calls.map(([path]) => path), ["/conversations/guest/p1/portfolio-review"]);
  assert.deepEqual(await diagnose(server({ body: "" }).api, posting, "resume"), { posting, resume: null });
});

test("세션이 끝났으면 일부 결과를 보이지 않고 오류를 넘긴다", async () => {
  await assert.rejects(diagnose(server({ resume: fail(401) }).api, posting), { status: 401 });
});
