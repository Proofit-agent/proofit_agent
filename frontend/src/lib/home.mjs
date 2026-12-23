import { coverageRows } from "./alerts.mjs";

// 알림은 당시 판단이다. 현재 판정은 공고 대화를 열어 확인한다.
export function homeRows(posts, alerts) {
  const latest = new Map();
  for (const alert of alerts) {
    const old = latest.get(alert.posting_id);
    if (!old || alert.id > old.id) latest.set(alert.posting_id, alert);
  }
  return posts.map(post => {
    const alert = latest.get(post.posting_id);
    return { post, alert: alert?.version === post.version ? alert : null };
  }).sort((a, b) => (b.alert?.id ?? 0) - (a.alert?.id ?? 0));
}

// 연결 해제는 공고 버전을 올리지 않고 알림도 만들지 않는다. 알림의 판단이나 충족률이 지금 대화와 다르면 옛 알림이다
export function staleAlert(alert, current) {
  const known = ["ACTION", "HOLD"]; // SILENT는 이전 판단을 유지했다는 뜻이라 비교하지 않는다
  const then = alert.changes?.decision_after || alert.decision, now = current.response?.decision;
  if (current.posting && current.posting.version !== alert.version) return true;
  if (known.includes(then) && known.includes(now) && then !== now) return true;
  return coverageRows(alert.changes?.coverage).some(({ key, value }) =>
    Number.isInteger(current.coverage?.[key]) && current.coverage[key] !== value);
}

// 채팅에 알릴 만한 소식인지 지금 대화와 비교한다. 옛 알림이거나, 같은 결과가 이미 대화에 카드로 있으면 알리지 않는다
export function worthTelling(alert, current, chat) {
  const result = (data) => JSON.stringify([data.posting?.version, data.response, data.coverage]);
  return !staleAlert(alert, current) && !chat.some((m) =>
    m.data?.posting?.posting_id === alert.posting_id && result(m.data) === result(current));
}

// 홈을 보는 동안 재평가가 끝났을 때의 안내
export function reviewNotice(count) {
  return count ? `지금 연결된 작업물로 공고 ${count}개를 다시 검토했어요.` : "지금 연결된 작업물로 다시 검토할 공고가 없어요.";
}

export function weekOf(now) {
  const monday = now.getDate() - (now.getDay() + 6) % 7;
  return Array.from({ length: 7 }, (_, n) =>
    new Date(now.getFullYear(), now.getMonth(), monday + n));
}

export function deadlines(posts, date) {
  return posts.filter(p => p.deadline && new Date(p.deadline).toDateString() === date.toDateString())
    .sort((a, b) => Date.parse(a.deadline) - Date.parse(b.deadline));
}
