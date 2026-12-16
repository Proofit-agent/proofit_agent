import assert from "node:assert/strict";
import test from "node:test";
import { api, conversation, reviewable, approvalBody, submitPosting } from "../src/lib/api.mjs";

const job = { company: "가상 기업", position: "시장 조사", raw_text: "설문 분석" };

for (const failure of ["PUT", "GET"]) {
  test(failure + " 응답 유실 후 재시도는 한 건만 등록한다", async (t) => {
    const pending = { current: null };
    const saved = new Set();
    let failed = false;
    t.mock.method(globalThis, "fetch", async (path, { method }) => {
      const id = path.split("/").at(-1);
      if (method === "PUT") saved.add(id);
      if (!failed && method === failure) {
        failed = true;
        throw new TypeError("응답 유실");
      }
      return Response.json(method === "PUT" ? null : { posting: { posting_id: id } });
    });
    await assert.rejects(submitPosting(pending, job), /응답 유실/);
    const result = await submitPosting(pending, { ...job });
    assert.deepEqual([...saved], [result.posting.posting_id]);
    assert.equal(pending.current, null);
    await submitPosting(pending, job);
    assert.equal(saved.size, 2);
  });
}

test("실패 뒤 기업명, 직무명, 본문 중 하나라도 바뀌면 새 ID로 보낸다", async (t) => {
  t.mock.method(globalThis, "fetch", async () => Response.json({}, { status: 503 }));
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
