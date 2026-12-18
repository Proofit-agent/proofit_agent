import assert from "node:assert/strict";
import test from "node:test";
import { api, openSession } from "../src/lib/api.mjs";

test("현재 탭에서 확인한 계정으로 세션을 열고, 계정이 바뀌면 저장하지 않는다", async (t) => {
  const requests = [];
  t.mock.method(globalThis, "fetch", async (path, options) => {
    requests.push([path, options.headers["X-Proofit-Context"]]);
    if (path === "/api/auth/me") return Response.json({ context: "device1", label: "a***@example.org" });
    if (path === "/api/session") return Response.json({ new: false });
    return Response.json({ detail: "로그인 상태가 바뀌었어요." }, { status: 401 });
  });
  assert.equal((await openSession()).label, "a***@example.org");
  await assert.rejects(api("/users/guest/works/til", "POST", { title: "test" }), { status: 401 });
  assert.deepEqual(requests, [
    ["/api/auth/me", undefined],
    ["/api/session", "device1"],
    ["/api/users/guest/works/til", "device1"],
  ]);
});
