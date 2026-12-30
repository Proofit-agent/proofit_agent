// 채팅 홈 대화(#95). 서버는 저장된 대화를 모델에 넣지 않으므로 화면이 최근 메시지를 보낸다.
export const MAX_MESSAGES = 20;
export const MAX_CHARS = 30000;
const MAX_TOTAL = 60000;

// 공고나 이력서 본문을 실행 요청으로 오인하지 않도록 짧은 한 줄만 비교한다.
function shortRequest(text) {
  const value = text.trim();
  if (value.length >= 80 || /[\r\n]/.test(value)) return "";
  return value.replace(/\s+/g, "").replace(/[?!.~。？！]+$/, "");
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
// history를 주면 그 공고의 대화도 저장된 것으로 바꾼다. 저장하지 않는 면접 안내 등(say 없음)은 남긴다. null은 대화를 읽지 못했다는 뜻이라 화면의 대화를 남긴다.
export function withPosting(chat, data, history) {
  const id = data.posting.posting_id;
  return [...chat.filter((m) => m.data?.posting?.posting_id !== id && !(history && m.say && m.room === id)), { data },
    ...(history === undefined ? [] : savedMessages(history, id))];
}

// 저장된 대화(#178)를 화면 메시지로 바꾼다. 행동 버튼은 저장하지 않아 다시 보이지 않는다
// room은 그 말이 오간 공고 ID다. 대화를 읽지 못했으면(null) 공고는 그대로 보여 주고 알리기만 한다
export function savedMessages(history, room) {
  if (!history) return [{ note: "이전 대화를 불러오지 못했어요. 잠시 후 공고를 다시 열어 주세요." }];
  return history.map((say) => (say.role === "user" ? { mine: say.content, say, room } : { note: say.content, say, room }));
}

// 대화를 지운 공고에서 나눈 말과 그 공고 카드를 화면에서 뺀다. 화면이 바로 답한 말도 room이 있으면 뺀다. 다른 대화는 남긴다
export const withoutRoom = (chat, id) => chat.filter((m) => m.room !== id && m.data?.posting?.posting_id !== id);

// 사이드바의 공고별 대화. 대화를 지운 공고는 다시 대화할 때까지 뺀다(#192)
export const chatRooms = (posts, deleted) => posts.filter((p) => !deleted.includes(p.posting_id)).slice(0, 5);

// 대화를 이 공고로 바꾼다. 아직 보지 않은 소식이 있으면 다른 공고의 소식은 남긴다
export function replaceWithPosting(chat, data, unseen, history = []) {
  return [...chat.filter((m) => unseen && m.news && m.alert?.posting_id !== data.posting.posting_id), { data },
    ...savedMessages(history, data.posting.posting_id)];
}

export const actionLabels = {
  analyze_posting: "이 공고 분석하기",
  find_postings: "공고 찾기 열기",
  add_til: "내 정보 열기",
  add_portfolio: "내 자료로 등록하기",
  add_github: "GitHub 작업물 추가하기",
  check_github: "새 작업 확인하기",
};

// 대화 메시지(say가 있는 항목)만 골라 서버 한도 안으로 자른다. 마지막은 이번 사용자 메시지다.
// 다른 공고의 대화방에서 나눈 말은 화면에 남아 있어도 보내지 않는다. 공고 없이 나눈 말은 이어서 보낸다.
export function outgoing(chat, text, room) {
  const messages = [...chat.filter((m) => m.say && (!m.room || m.room === room?.posting_id)).map((m) => m.say), { role: "user", content: text }];
  let start = Math.max(0, messages.length - MAX_MESSAGES);
  const size = (from) => messages.slice(from).reduce((n, m) => n + m.content.length, 0);
  while (start < messages.length - 1 && size(start) > MAX_TOTAL) start++;
  return messages.slice(start);
}

// 공고 대화방이면 공고 ID를 함께 보낸다(#178). 본문은 서버가 이 세션에 저장된 것을 읽는다.
export function chatBody(messages, room) {
  return room ? { messages, posting_id: room.posting_id } : { messages };
}

// 행동이 가리키는 원문은 보낸 메시지에서 그대로 꺼낸다. 모델이 다시 쓴 글은 쓰지 않는다.
export function withSource(action, messages) {
  if (!action) return null;
  const source = messages[action.source_index];
  return { ...action, source: source?.role === "user" ? source.content : "" };
}

// 면접을 언급한 상담 질문은 채팅으로 보낸다. 실행 요청으로 문장이 끝나야 면접을 연다.
const INTERVIEW_PREFIX = /^면접을?(?:좀)?(?:같이)?(?:(?:질문)?연습을?|준비를?|대비를?)?(?:좀)?/;
const COMMAND = /^(?:시작해?|열어|(?:시작해|진행해|도와|해|봐|열어)(?:줘요?|주라|주세요|줄래요?|줄수있(?:어|어요|나요|을까|을까요))|부탁해요?|부탁할게요?|부탁드립니다)$/;
const INTENT = /^(?:(?:시작|진행)?(?:하자|할래요?|할게요?)|(?:해)?(?:보자|볼래요?)|(?:시작하|진행하|하|해보|보)고싶(?:어요?|은데요?|다|습니다))$/;

export function interviewRequest(text) {
  const value = shortRequest(text);
  const start = value.lastIndexOf("면접");
  if (start < 0 || /어떻게|하지마|하지말|안할래/.test(value)) return false;
  // "면접 대비로 모의 면접 시작해 줘"처럼 마지막 면접 뒤의 요청만 본다.
  const request = value.slice(start).replace(INTERVIEW_PREFIX, "");
  return COMMAND.test(request) || INTENT.test(request);
}

// 응답은 바로 앞에서 제안한 면접에만 연결한다. 저장·승인 버튼에는 적용하지 않는다.
export function interviewReply(last, text) {
  if (!last?.choose) return null;
  const value = shortRequest(text);
  if (/^(?:아니(?:요|에요)?|됐어(?:요)?|괜찮아(?:요)?|(?:다음에|나중에)(?:할게요?)?|취소(?:해줘|해주세요)?)$/.test(value)) return "cancel";
  if (last.practice && /^(?:내|제)?(?:작업물|깃허브|github|포트폴리오|이력서|정보)(?:로|으로)(?:할게요?|해줘|시작해줘|해주세요)?$/i.test(value))
    return "works";
  if (!last.practice || !last.offeredPractice) return null;
  if (/^(?:응응?|네네?|좋아(?:요)?|그래(?:요)?|ㅇㅇ|예)[,]*(?:부탁해요?|해줘|해주세요|시작해줘)?$/.test(value)) return "works";
  return null;
}

export function interviewPosting(chat, text) {
  const value = shortRequest(text);
  if (/다른공고|공고없이|공고말고/.test(value)) return null;
  // "이 공고랑 내 이력서로"처럼 공고와 자료를 함께 말하면 공고를 우선한다.
  const explicitJob = /(?:이|그|방금|직전|분석한)공고/.test(value);
  if (!explicitJob && /(?:작업물|깃허브|github|포트폴리오|이력서|내정보)(?:로|으로|기반|만으로)/i.test(value)) return null;
  const last = chat.findLast(m => m.data?.posting || m.interview || (!explicitJob && (m.workInterview || m.workAdded)));
  return last?.data?.posting || last?.interview || null;
}

// "공고 추천해줘", "내 포트폴리오에 맞는 공고 찾아줘"처럼 나에게 맞는 공고를 묻는 말이다.
// 지역이나 직무를 넣은 검색과 추천 기준을 묻는 질문은 일반 대화에 남긴다.
const PLEASE = "(?:줘요?|주라|주세요|주실래요|주시겠어요|줄래요?|(?:줄|주실)수있(?:어요?|나요|을까요?)|부탁(?:해요?|드려요|드립니다)?)";
const FOR_ME = "(?:(?:나|저)(?:한테|에게|랑)|[내제]게)(?:잘)?맞는|(?:내|제)?(?:이력서?|경력|스펙|포트폴리오|작업물|경험)"
  + "(?:(?:에|이랑|랑|과|와)(?:잘)?맞는|으?로|[을를]?보고|[을를]?(?:기준|기반|바탕)으로)";
const RECOMMEND = new RegExp(`^(${FOR_ME})?(맞춤형?|추천)?(?:채용)?공고[을를]?(?:좀)?`
  + `(?:(추천)(?:을?(?:좀)?해?${PLEASE}?|받고싶(?:어요?|습니다))|(?:찾아|보여|알려|열어|확인해)${PLEASE}|보고싶어요?|있(?:어요?|나요|을까요?))?$`);

function recommendRequest(value) {
  const match = RECOMMEND.exec(value);
  // "공고"나 "공고 찾아줘"만으로는 전체 공고를 찾는지 알 수 없어 대화에 맡긴다.
  return !!match && !!(match[1] || match[2] || match[3]);
}

// 전체 문장이 특정 화면을 열어 달라는 요청일 때만 바로가기를 제시한다.
// 기업명, 직무, 붙여넣은 본문이나 사용법 질문은 일반 대화에 남긴다.
export function menuRequest(text) {
  if (recommendRequest(shortRequest(text))) return "discover";
  const value = shortRequest(text);
  const match = /^(?:내|제|나한테맞는|저한테맞는|나에게맞는|저에게맞는)?(맞춤형?(?:채용)?공고|저장한공고|공고직접분석|공고찾기|내정보|이력서관리|이력서|포트폴리오연동|포트폴리오|진단하기|새소식|사용가이드)(?:을|를)?(?:좀)?(.*)$/.exec(value);
  if (!match) return null;
  const [, target, request] = match;
  if (target === "이력서" && /^(?:(?:진단|검토|분석|첨삭)을?(?:좀)?(?:해|열어)?|봐)(?:줘요?|주라|주세요|줄래요?|줄수있(?:어|어요|나요|을까|을까요)|부탁해요?|시작|하자|하고싶어(?:요)?)?$/.test(request))
    return "review";
  if (target.startsWith("맞춤") && /^(?:찾아|추천해)(?:줘요?|주세요|줄래요?)$/.test(request)) return "discover";
  if (!/^(?:(?:보여|열어|확인해)(?:줘요?|주세요|줄래요?)?|보고싶(?:어|어요)|보고싶다|보기|열기)?$/.test(request)) return null;
  if (target.startsWith("맞춤")) return "discover";
  return ({ 저장한공고: "saved", 공고직접분석: "job", 공고찾기: "jobs", 내정보: "me", 이력서관리: "me", 이력서: "me", 포트폴리오연동: "me", 포트폴리오: "me", 진단하기: "review",
    새소식: "alerts", 사용가이드: "guide" })[target] || null;
}
