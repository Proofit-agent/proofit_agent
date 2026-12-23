// 저장 공고 알림(#111): 재평가로 어떤 요건의 판단이 어떻게 바뀌었는지 화면 문구로 바꾼다.
export const statusLabels = {
  confirmed: "근거 확인",
  partial: "일부 확인",
  self_reported: "본인 진술",
  unverified: "미확인",
};
const decisionLabels = { ACTION: "지원 준비", HOLD: "보완 필요", SILENT: "변화 없음" };
const causeLabels = { posting: "공고가 바뀌어 다시 봤어요", work: "새 작업물로 다시 봤어요" };

export function coverageRows(coverage) {
  return [["required", "필수"], ["preferred", "우대"]].flatMap(([key, label]) => {
    const entry = coverage?.[key];
    const value = entry?.after ?? entry;
    if (!Number.isInteger(value) || value < 0 || value > 100) return [];
    const before = Number.isInteger(entry?.before) ? entry.before + "% → " : "";
    return [{ key, label, value, text: before + value + "%" }];
  });
}

export function alertInfo(alert) {
  const changes = alert.changes || {};
  // 이전 판단이 SILENT면 그 전의 실제 판단을 알 수 없어 "→"를 보이지 않는다
  const before = changes.decision_before !== "SILENT" && decisionLabels[changes.decision_before];
  const after = decisionLabels[changes.decision_after || alert.decision];
  return {
    cause: causeLabels[alert.cause] || causeLabels.posting,
    decision: before && after && before !== after ? `${before} → ${after}` : after || "",
    requirements: (changes.requirements || []).map((r) => ({
      key: r.requirement_id,
      commits: (r.commits || []).filter(c =>
        /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/commit\/[a-f0-9]{40}$/.test(c.url)),
      text: r.text || r.requirement_id,
      before: r.before ? statusLabels[r.before] || r.before : "새 요건",
      after: r.after ? statusLabels[r.after] || r.after : "공고에서 빠짐",
      note: r.note || "",
      postingChanged: Boolean(r.posting_changed),
    })),
  };
}

// 채팅에 먼저 알릴 소식. 공고마다 최신 하나만 보고, 읽지 않았고 이 화면에서 아직 알리지 않은 것을 오래된 순으로 돌려준다.
// 최신을 이미 읽었으면 그보다 오래된 안 읽은 알림은 지난 판단이라 알리지 않는다.
// told는 이미 알린 알림 ID다. holdWork면 작업물 재평가 소식은 재평가가 끝날 때까지 미룬다.
export function freshAlerts(alerts, told, holdWork = false) {
  const latest = new Map();
  for (const alert of alerts) {
    if (!(latest.get(alert.posting_id)?.id > alert.id)) latest.set(alert.posting_id, alert);
  }
  return [...latest.values()]
    .filter((a) => !a.read_at && !told.has(a.id) && !(holdWork && a.cause === "work"))
    .sort((a, b) => a.id - b.id);
}

export const MAX_NEWS = 3; // 한 번에 채팅에 풀어 쓰는 소식 수. 나머지는 새 소식에서 보게 한다

export function alertNote(alert) {
  const info = alertInfo(alert);
  const changed = info.requirements.slice(0, 2).map((r) => `${r.text}: ${r.before} → ${r.after}`);
  const more = info.requirements.length - changed.length;
  return [
    `${alert.company} · ${alert.position}`,
    [info.cause, info.decision && "판단: " + info.decision].filter(Boolean).join(" · "),
    ...coverageRows(alert.changes?.coverage).map((row) => `${row.label} 요건 충족률 ${row.text}`),
    ...changed,
    more > 0 && `그 밖에 요건 ${more}개가 바뀌었어요.`,
  ].filter(Boolean).join("\n");
}

// news 표시는 사용자가 요청하지 않은 소식이라는 뜻이다. 대화를 바꾸거나 스크롤할 때 구분한다
export function newsMessages(alerts) {
  const shown = alerts.slice(-MAX_NEWS);
  const rest = alerts.length - shown.length;
  return [
    ...(rest ? [{ note: `다른 공고 ${rest}개에도 새 소식이 있어요.`, jump: "alerts", news: true }] : []),
    ...shown.map((alert) => ({ note: alertNote(alert), alert, news: true })),
  ];
}

// 면접 연습이나 되묻는 질문 바로 뒤에 끼어들면 이어지는 답이 다른 뜻이 된다. 그동안은 미룬다.
// finished는 면접 창을 닫은 메시지다. 창을 닫았으면 더 미루지 않는다
export const interrupts = (last, finished) =>
  last !== finished && Boolean(last?.choose || last?.interview || last?.workInterview);
