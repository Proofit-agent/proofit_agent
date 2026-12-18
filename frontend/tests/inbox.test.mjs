import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

// 받은 공고함은 번들 없이 서버가 그대로 내려주는 HTML이라, 스크립트를 가짜 DOM에서 직접 돌려 요청을 확인한다.
const html = await readFile(new URL("../src/app/inbox.html", import.meta.url), "utf-8");
const script = html.slice(html.indexOf("<script>") + 8, html.indexOf("</script>"));

function page(fetch) {
  const node = () => ({ textContent: "", replaceChildren() {}, append() {}, prepend() {}, setAttribute() {}, scrollIntoView() {} });
  const nodes = {};
  const listeners = {};
  const channels = [];
  const context = {
    fetch, URLSearchParams, Error, Date, console,
    location: { search: "", reload() { context.reloaded = (context.reloaded || 0) + 1; } },
    document: { title: "", getElementById: (id) => (nodes[id] ||= node()), createElement: node },
    window: { addEventListener: (type, run) => { listeners[type] = run; } },
    BroadcastChannel: class { constructor() { channels.push(this); } },
    setInterval() {},
  };
  vm.runInNewContext(script, context);
  return { context, nodes, listeners, channels };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

test("받은 공고함은 처음 확인한 계정의 context를 모든 요청에 붙이고, 계정이 바뀌면 401을 그대로 알린다", async () => {
  const requests = [];
  let switched = false;
  const { nodes } = page(async (url, options) => {
    requests.push([url, options.method, options.headers["X-Proofit-Context"]]);
    if (url === "/api/auth/me") return Response.json({ context: "device1", label: "a***@example.org" });
    if (url === "/api/session") return Response.json({ new: false });
    if (switched) return Response.json({ detail: "로그인 상태가 바뀌었어요. 새로고침해 주세요." }, { status: 401 });
    return Response.json([]);
  });
  await settle();
  assert.deepEqual(requests.slice(0, 3), [
    ["/api/auth/me", "GET", undefined],
    ["/api/session", "POST", "device1"],
    ["/api/users/guest/alerts", "GET", "device1"],
  ]);
  switched = true;
  nodes.jobs.onclick();
  await settle();
  assert.ok(requests.slice(3).every(([, , ctx]) => ctx === "device1"));
  assert.equal(nodes.status.textContent, "로그인 상태가 바뀌었어요. 새로고침해 주세요.");
});

test("다른 탭의 로그인 변경이나 뒤로 가기 복원이면 새로 연다", async () => {
  const { context, listeners, channels } = page(async () => new Promise(() => {}));
  channels[0].onmessage();
  listeners.pageshow({ persisted: false });
  listeners.pageshow({ persisted: true });
  assert.equal(context.reloaded, 2);
});
