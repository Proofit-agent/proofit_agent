// 채팅에 알리기 전에 알림마다 지금 대화를 한 번 조회한다. 조회 중에 알림 목록이 갱신돼도 같은 알림은 다시 조회하지 않는다.
// 모두 끝나면 바로, 느린 공고가 남아 있으면 wait 뒤에 끝난 것부터 ready로 알린다. 함께 끝난 소식은 한 번에 묶인다.
export function alertLookups(load, ready, wait = 1000) {
  const entries = new Map(); // 알림 ID → { done, current }
  let timer;
  function flush() {
    clearTimeout(timer);
    timer = undefined;
    ready();
  }
  function settle() {
    const all = [...entries.values()];
    if (!all.some((e) => e.done)) return;
    if (all.every((e) => e.done)) flush();
    else timer ??= setTimeout(flush, wait);
  }
  function start(alert) {
    const entry = { done: false, current: null };
    entries.set(alert.id, entry);
    const finish = (current) => {
      if (entries.get(alert.id) !== entry) return; // 비운 뒤에 온 응답은 옛 판단일 수 있다
      Object.assign(entry, { done: true, current });
      settle();
    };
    load(alert.posting_id).then(finish, (error) => {
      if (error?.status === 404) return finish(null);
      // 확인하지 못한 공고는 다음 알림 조회 때 다시 본다
      if (entries.get(alert.id) !== entry) return;
      entries.delete(alert.id);
      settle();
    });
  }
  return {
    // 아직 조회하지 않은 알림은 조회를 시작하고, 확인이 끝난 알림은 지금 대화와 함께 한 번만 돌려준다
    take(alerts) {
      for (const alert of alerts) if (!entries.has(alert.id)) start(alert);
      return alerts.filter((a) => entries.get(a.id).done).map((alert) => {
        const { current } = entries.get(alert.id);
        entries.delete(alert.id);
        return { alert, current };
      });
    },
    clear() {
      entries.clear();
      clearTimeout(timer);
      timer = undefined;
    },
  };
}
