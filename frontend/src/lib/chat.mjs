// 채팅 홈 대화(#95). 서버는 대화를 저장하지 않으므로 화면이 최근 메시지를 보낸다.
export const MAX_MESSAGES = 20;
export const MAX_CHARS = 30000;
const MAX_TOTAL = 60000;

export function roadmapRequest(value) {
  return value.length < 80 && !value.includes("\n") &&
    /^(?:(?:내|저장한|지원할|공고|공고로|공고별|기준으로|성장|학습|취업|준비)\s*)*로드맵(?:을)?\s*(?:(?:보여|만들어|짜|작성해|추천해|알려)\s*(?:줘|주세요|줄래요?|줄 수 있나요)?|부탁해요?)?[?!.]*$/.test(value);
}

// 로드맵에서 연 공고는 대화에 덧붙인다. 같은 공고의 이전 카드는 최신 것으로 바꾼다.
export function withPosting(chat, data) {
  return [...chat.filter((m) => m.data?.posting?.posting_id !== data.posting.posting_id), { data }];
}

export const actionLabels = {
  analyze_posting: "이 공고 분석하기",
  find_postings: "공고 찾기 열기",
  add_til: "포트폴리오 연동 열기",
  add_portfolio: "포트폴리오로 등록하기",
  add_github: "GitHub 작업물 추가하기",
  check_github: "새 작업 확인하기",
};

// 대화 메시지(say가 있는 항목)만 골라 서버 한도 안으로 자른다. 마지막은 이번 사용자 메시지다.
export function outgoing(chat, text) {
  const messages = [...chat.filter((m) => m.say).map((m) => m.say), { role: "user", content: text }];
  let start = Math.max(0, messages.length - MAX_MESSAGES);
  const size = (from) => messages.slice(from).reduce((n, m) => n + m.content.length, 0);
  while (start < messages.length - 1 && size(start) > MAX_TOTAL) start++;
  return messages.slice(start);
}

// 행동이 가리키는 원문은 보낸 메시지에서 그대로 꺼낸다. 모델이 다시 쓴 글은 쓰지 않는다.
export function withSource(action, messages) {
  if (!action) return null;
  const source = messages[action.source_index];
  return { ...action, source: source?.role === "user" ? source.content : "" };
}

// 채팅의 "모의 면접 시작해 줘" 같은 짧은 요청은 모델에 보내지 않고 AI 심층 면접으로 잇는다.
const INTERVIEW = /모의\s*면접|심층\s*면접|면접\s*(질문\s*)?연습|면접을?\s*(시작|보자|볼래)/i;
const REQUEST = /해\s*줘|하자|시작|열어|보고\s*싶|하고\s*싶|할래|보자|볼래/;

export function interviewRequest(text) {
  const value = text.trim();
  return value.length < 80 && INTERVIEW.test(value) && REQUEST.test(value);
}
