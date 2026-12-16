import assert from "node:assert/strict";
import test from "node:test";
import { api, conversation, reviewable, approvalBody } from "../src/lib/api.mjs";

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
