import assert from "node:assert/strict";
import test from "node:test";
import { alertInfo, alertNote, coverageRows, freshAlerts, interrupts, newsMessages } from "../src/lib/alerts.mjs";

test("요건별 이전·이후 상태와 이유, 공고 문구 변경을 보인다", () => {
  const info = alertInfo({
    cause: "work", decision: "ACTION",
    changes: {
      decision_before: "HOLD", decision_after: "ACTION",
      requirements: [
        { requirement_id: "r1", text: "설문 분석", before: "unverified", after: "confirmed", note: "커밋에서 확인", posting_changed: false },
        { requirement_id: "r2", text: "SQL", before: null, after: "unverified", note: "", posting_changed: true },
        { requirement_id: "r3", text: "", before: "partial", after: null, note: "", posting_changed: true },
      ],
    },
  });
  assert.equal(info.cause, "새 작업물로 다시 봤어요");
  assert.equal(info.decision, "보완 필요 → 지원 준비");
  assert.deepEqual(info.requirements.map((r) => [r.text, r.before, r.after, r.postingChanged]), [
    ["설문 분석", "미확인", "근거 확인", false],
    ["SQL", "새 요건", "미확인", true],
    ["r3", "일부 확인", "공고에서 빠짐", true],
  ]);
  assert.equal(info.requirements[0].note, "커밋에서 확인");
});

test("변화 기록이 없는 예전 알림은 원인과 판단만 보인다", () => {
  const info = alertInfo({ decision: "ACTION", changes: {} });
  assert.equal(info.cause, "공고가 바뀌어 다시 봤어요");
  assert.equal(info.decision, "지원 준비");
  assert.deepEqual(info.requirements, []);
});

test("이전 판단이 SILENT면 이후 판단만 보인다", () => {
  const info = alertInfo({ decision: "HOLD", changes: { decision_before: "SILENT", decision_after: "HOLD" } });
  assert.equal(info.decision, "보완 필요");
});

test("충족률 0%와 없는 구간을 구분하고 전후 변화를 표시한다", () => {
  assert.deepEqual(coverageRows(null), []);
  assert.equal(coverageRows({ required: 0 })[0].text, "0%");
  assert.deepEqual(coverageRows({ preferred: { before: 50, after: 75 } }),
    [{ key: "preferred", label: "우대", value: 75, text: "50% → 75%" }]);
});

test("요건에 연결된 GitHub 커밋 원문만 표시한다", () => {
  const commit = { label: "org/demo", url: "https://github.com/org/demo/commit/" + "a".repeat(40) };
  const info = alertInfo({ changes: { requirements: [{ commits: [commit, { url: "javascript:void(0)" }] }] } });
  assert.deepEqual(info.requirements[0].commits, [commit]);
});

const news = (id, posting_id, more = {}) => ({ id, posting_id, company: "회사", position: posting_id, cause: "posting",
  decision: "HOLD", read_at: null, changes: {}, ...more });

test("채팅에는 읽지 않고 알리지 않은 소식만 공고마다 최신 하나로 알린다", () => {
  const alerts = [news(5, "a"), news(4, "b", { read_at: "2026-12-22" }), news(3, "a"), news(2, "c", { cause: "work" }), news(1, "d")];
  const ids = (...args) => freshAlerts(alerts, ...args).map((a) => a.id);
  assert.deepEqual(ids(new Set()), [1, 2, 5]);
  assert.deepEqual(ids(new Set([5, 3, 1])), [2]);
  assert.deepEqual(ids(new Set(), true), [1, 5]);
});

test("최신 소식을 읽었으면 같은 공고의 더 오래된 안 읽은 소식은 알리지 않는다", () => {
  const read = { read_at: "2026-12-23" };
  assert.deepEqual(freshAlerts([news(5, "a", read), news(3, "a")], new Set()), []);
  assert.deepEqual(freshAlerts([news(3, "a"), news(5, "a", read)], new Set()), []);
  // 미룬 작업물 소식이 최신이면 그 전 판단을 대신 알리지 않는다
  assert.deepEqual(freshAlerts([news(5, "a", { cause: "work" }), news(3, "a")], new Set(), true), []);
});

test("소식 문구는 원인, 판단, 충족률, 바뀐 요건을 담고 요건은 두 개까지만 쓴다", () => {
  const requirement = (id) => ({ requirement_id: id, text: id, before: "unverified", after: "confirmed" });
  const note = alertNote(news(1, "백엔드", { cause: "work", changes: { decision_before: "HOLD", decision_after: "ACTION",
    coverage: { required: { before: 50, after: 100 } }, requirements: ["r1", "r2", "r3"].map(requirement) } }));
  assert.equal(note, ["회사 · 백엔드", "새 작업물로 다시 봤어요 · 판단: 보완 필요 → 지원 준비", "필수 요건 충족률 50% → 100%",
    "r1: 미확인 → 근거 확인", "r2: 미확인 → 근거 확인", "그 밖에 요건 1개가 바뀌었어요."].join("\n"));
});

test("소식이 많으면 최신 세 건만 풀어 쓰고 나머지는 새 소식으로 안내한다", () => {
  const messages = newsMessages([1, 2, 3, 4, 5].map((n) => news(n, "p" + n)));
  assert.deepEqual([messages[0].jump, messages.slice(1).map((m) => m.alert.id)], ["alerts", [3, 4, 5]]);
  assert.match(messages[0].note, /2개/);
  assert.deepEqual(newsMessages([]), []);
});

test("면접 질문에 답할 차례에는 소식이 끼어들지 않는다", () => {
  assert.equal(interrupts({ choose: true }), true);
  assert.equal(interrupts({ note: "안내" }), false);
  assert.equal(interrupts(undefined), false);
  assert.equal(interrupts(undefined, null), false);
});

test("면접 창을 닫으면 미룬 소식을 알리고, 다음 면접 질문에는 다시 미룬다", () => {
  const interview = { interview: { posting_id: "a" } }, works = { workInterview: true };
  assert.equal(interrupts(interview, null), true);
  assert.equal(interrupts(interview, interview), false);
  assert.equal(interrupts(works, interview), true);
});
