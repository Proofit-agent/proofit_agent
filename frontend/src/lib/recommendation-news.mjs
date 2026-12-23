export function canShowNews(dashboard, last) {
  return dashboard || !(last?.choose || last?.interview || last?.workInterview);
}

export function visibleNews(items, posts, now = Date.now()) {
  return items.filter(j => !posts.some(p => p.posting_id === j.posting_id)
    && (!j.deadline || Date.parse(j.deadline) > now));
}
