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

export function weekOf(now) {
  const monday = now.getDate() - (now.getDay() + 6) % 7;
  return Array.from({ length: 7 }, (_, n) =>
    new Date(now.getFullYear(), now.getMonth(), monday + n));
}

export function deadlines(posts, date) {
  return posts.filter(p => p.deadline && new Date(p.deadline).toDateString() === date.toDateString())
    .sort((a, b) => Date.parse(a.deadline) - Date.parse(b.deadline));
}
