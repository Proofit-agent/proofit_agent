// 저장 공고 알림(#111): 재평가로 어떤 요건의 판단이 어떻게 바뀌었는지 화면 문구로 바꾼다.
export const statusLabels = {
  confirmed: "근거 확인",
  partial: "일부 확인",
  self_reported: "본인 진술",
  unverified: "미확인",
};
const decisionLabels = { ACTION: "지원 준비", HOLD: "보류", SILENT: "변화 없음" };
const causeLabels = { posting: "공고가 바뀌어 다시 봤어요", work: "새 작업물로 다시 봤어요" };

export function alertInfo(alert) {
  const changes = alert.changes || {};
  const before = decisionLabels[changes.decision_before];
  const after = decisionLabels[changes.decision_after || alert.decision];
  return {
    cause: causeLabels[alert.cause] || causeLabels.posting,
    decision: before && after && before !== after ? `${before} → ${after}` : after || "",
    requirements: (changes.requirements || []).map((r) => ({
      key: r.requirement_id,
      text: r.text || r.requirement_id,
      before: r.before ? statusLabels[r.before] || r.before : "새 요건",
      after: r.after ? statusLabels[r.after] || r.after : "공고에서 빠짐",
      note: r.note || "",
      postingChanged: Boolean(r.posting_changed),
    })),
  };
}
