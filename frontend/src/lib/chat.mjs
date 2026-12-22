// 채팅 홈 대화(#95). 서버는 대화를 저장하지 않으므로 화면이 최근 메시지를 보낸다.
export const MAX_MESSAGES = 20;
export const MAX_CHARS = 30000;
const MAX_TOTAL = 60000;

// 공고나 이력서 본문을 실행 요청으로 오인하지 않도록 짧은 한 줄만 비교한다.
function shortRequest(text) {
  const value = text.trim();
  if (value.length >= 80 || /[\r\n]/.test(value)) return "";
  return value.replace(/\s+/g, "").replace(/[?!.]+$/, "");
}

export function roadmapRequest(text) {
  const value = shortRequest(text);
  const prefix = /^(?:(?:나|저)(?:한테|에게)?맞는|맞춤형?|내|제|저장한|지원할|공고(?:로|별)?|기준으로|성장|학습|취업|준비)*로드맵을?/;
  const match = prefix.exec(value);
  if (!match) return false;
  const request = value.slice(match[0].length);
  return /^(?:(?:보여|만들어|짜|작성해|추천해|알려)(?:줘|주세요|줄래요?|줄수있나요)?|부탁해요?|부탁드립니다)?$/.test(request);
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

// 면접을 언급한 상담 질문은 채팅으로 보낸다. 실행 요청으로 문장이 끝나야 면접을 연다.
const INTERVIEW_PREFIX = /^면접을?(?:(?:질문)?연습을?)?(?:좀)?/;
const COMMAND = /^(?:시작해?|열어|(?:시작해|진행해|해|봐|열어)(?:줘|주세요|줄래요?|줄수있나요)|부탁해요?|부탁드립니다)$/;
const INTENT = /^(?:(?:시작|진행)?(?:하자|할래요?|할게요?)|(?:해)?(?:보자|볼래요?)|(?:시작하|진행하|하|해보|보)고싶(?:어|은데)요?)$/;

export function interviewRequest(text) {
  const value = shortRequest(text);
  const start = value.lastIndexOf("면접");
  if (start < 0 || value.includes("어떻게")) return false;
  // "면접 대비로 모의 면접 시작해 줘"처럼 마지막 면접 뒤의 요청만 본다.
  const request = value.slice(start).replace(INTERVIEW_PREFIX, "");
  return COMMAND.test(request) || INTENT.test(request);
}
