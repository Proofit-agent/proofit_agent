import assert from "node:assert/strict";
import test from "node:test";
import { api, conversation, reviewable, approvalBody, submitPosting, gatewayTimeout } from "../src/lib/api.mjs";

const job = { company: "가상 기업", position: "시장 조사", raw_text: "설문 분석" };

for (const failure of ["PUT", "GET"]) {
  test(failure + " 응답 유실 후 재시도는 한 건만 등록한다", async (t) => {
    const pending = { current: null };
    const saved = new Map();
    let failed = false;
    t.mock.method(globalThis, "fetch", async (path, { method }) => {
      if (path.endsWith("/postings")) return Response.json([...saved.values()]);
      const id = path.split("/").at(-1);
      if (method === "PUT") saved.set(id, { ...job, posting_id: id });
      if (!failed && method === failure) {
        failed = true;
        throw new TypeError("응답 유실");
      }
      return Response.json(method === "PUT" ? null : { posting: { posting_id: id } });
    });
    await assert.rejects(submitPosting(pending, job), /응답 유실/);
    const result = await submitPosting(pending, { ...job });
    assert.deepEqual([...saved.keys()], [result.posting.posting_id]);
    assert.equal(pending.current, null);
    await submitPosting(pending, job);
    assert.equal(saved.size, 1);
  });
}

test("첫 요청의 저장 결과가 아직 목록에 없어도 같은 ID로 재시도한다", async (t) => {
  const ids = [];
  t.mock.method(globalThis, "fetch", async (path, { method }) => {
    if (path.endsWith("/postings")) return Response.json([]);
    const id = path.split("/").at(-1);
    if (method === "PUT") {
      ids.push(id);
      if (ids.length === 1) throw new TypeError("연결 끊김");
      return Response.json(null);
    }
    return Response.json({ posting: { posting_id: id } });
  });
  const pending = { current: null };
  await assert.rejects(submitPosting(pending, job), /연결 끊김/);
  const result = await submitPosting(pending, job);
  assert.deepEqual(ids, [result.posting.posting_id, result.posting.posting_id]);
});

test("S02: 완료된 공고는 새로고침 뒤에도 추가 분석 없이 최신 대비 팩과 승인을 연다", async (t) => {
  const saved = new Map();
  let writes = 0;
  t.mock.method(globalThis, "fetch", async (path, { method, body }) => {
    if (path.endsWith("/postings")) return Response.json([...saved.values()].map((d) => d.posting));
    const id = path.split("/").at(-1);
    if (method === "PUT") {
      writes++;
      saved.set(id, {
        posting: { ...JSON.parse(body), posting_id: id },
        pack: { pack_id: "pack-" + writes },
        approval: { approval_id: "approval-" + writes, status: "pending" },
      });
      return Response.json(null);
    }
    return Response.json(saved.get(id));
  });
  const pending = { current: null };
  const first = await submitPosting(pending, job);
  assert.deepEqual(await submitPosting(pending, job), first);
  assert.equal(writes, 1);
  for (const key of Object.keys(job)) {
    await submitPosting(pending, { ...job, [key]: "변경" });
  }
  saved.get(first.posting.posting_id).approval.status = "approved";
  const again = await submitPosting({ current: null }, job);
  assert.equal(writes, 4);
  assert.deepEqual(again, { ...first, approval: { ...first.approval, status: "approved" } });
});

test("실패 뒤 기업명, 직무명, 본문 중 하나라도 바뀌면 새 ID로 보낸다", async (t) => {
  t.mock.method(globalThis, "fetch", async (path) =>
    path.endsWith("/postings") ? Response.json([]) : Response.json({}, { status: 503 }),
  );
  for (const key of Object.keys(job)) {
    const pending = { current: null };
    await assert.rejects(submitPosting(pending, job));
    const id = pending.current.id;
    await assert.rejects(submitPosting(pending, { ...job, [key]: "변경" }));
    assert.notEqual(pending.current.id, id);
  }
});

const data = {
  posting: { version: 2 },
  pack: { pack_id: "p2", posting_version: 2, sentence: { after: "제안" } },
  approval: { posting_version: 2, pack_id: "p2", approval_id: "a2", status: "pending", document_hash: "h2" },
};

test("대기 중인 문장과 승인 버전이 일치해야 검토할 수 있다", () => {
  assert.equal(reviewable(data), true);
  assert.equal(reviewable({ ...data, posting: { version: 3 } }), false);
  const unchanged = { ...data, posting: { version: 3 }, response: { decision: "SILENT" } };
  assert.equal(reviewable(unchanged), true);
  assert.equal(reviewable({ ...unchanged, approval: { ...data.approval, status: "invalidated" } }), false);
  assert.equal(reviewable({ ...data, pack: null }), false);
  assert.equal(reviewable({ ...data, pack: { ...data.pack, sentence: null } }), false);
  for (const change of [
    { pack_id: "other" },
    { posting_version: 1 },
    { status: "rejected" },
    { status: "approved" },
    { status: "invalidated" },
  ]) {
    assert.equal(reviewable({ ...data, approval: { ...data.approval, ...change } }), false);
  }
});

test("사용자가 누른 승인 ID와 문장 해시를 그대로 전송한다", async (t) => {
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({ status: "rejected" }));
  const result = await api(conversation("한 글?") + "/approval", "POST", approvalBody(data.approval, false));
  const [path, options] = request.mock.calls[0].arguments;
  assert.equal(path, "/api/conversations/guest/" + encodeURIComponent("한 글?") + "/approval");
  assert.equal(options.cache, "no-store");
  assert.deepEqual(JSON.parse(options.body), { approval_id: "a2", document_hash: "h2", approve: false });
  assert.equal(result.status, "rejected");
});

test("정정·재평가 대기 안내와 상태 코드를 보존한다", async (t) => {
  t.mock.method(globalThis, "fetch", async () => Response.json({ detail: "재평가 중" }, { status: 409 }));
  await assert.rejects(api("/test"), { status: 409, message: "재평가 중" });
});

test("세션 초기화는 응답 본문 없이 완료된다", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response(null, { status: 204 }));
  assert.equal(await api("/session", "DELETE"), null);
});

test("함수 시간 한도에 걸린 상태 조회는 실패가 아니라 다시 물을 대상이다", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response("<html>timeout</html>", { status: 504 }));
  const error = await api("/users/guest/works/reassess").catch((e) => e);
  assert.equal(gatewayTimeout(error), true);
  for (const status of [400, 409, 500]) assert.equal(gatewayTimeout({ status }), false);
  assert.equal(gatewayTimeout(Error("API 연결을 확인해 주세요.")), false);
});
