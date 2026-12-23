export function canShowNews(dashboard, last) {
  return dashboard || !(last?.choose || last?.interview || last?.workInterview);
}

export function visibleNews(items, posts, now = Date.now()) {
  return items.filter(j => !posts.some(p => p.posting_id === j.posting_id)
    && (!j.deadline || Date.parse(j.deadline) > now));
}

export function newsTitle(jobs) {
  const pending = jobs.filter(job => job.pending).length;
  if (!pending) return `내 경험과 맞는 새 공고 ${jobs.length}건을 찾았어요.`;
  if (pending === jobs.length) return `저장한 공고 ${pending}건의 분석이 아직 끝나지 않았어요.`;
  return `분석 대기 ${pending}건 · 새 맞춤 공고 ${jobs.length - pending}건`;
}
