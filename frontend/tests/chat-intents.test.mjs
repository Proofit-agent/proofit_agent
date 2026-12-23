import test from "node:test";
import assert from "node:assert/strict";
import { interviewPosting, interviewReply, interviewRequest, menuRequest, roadmapRequest } from "../src/lib/chat.mjs";

const examples = {
  roadmap: [
    "로드맵 보여줘", "저장한 공고 기준으로 로드맵 보여줘", "내 성장 로드맵을 만들어줘",
    "나한테 맞는 학습 로드맵 추천해줘", "성장 로드맵 짜 줘",
  ],
  interview: [
    "모의 면접 시작해 줘", "심층 면접 하자", "면접 질문 연습하고 싶어", "면접 연습 부탁해", "기술 면접 봐줘",
    "모의 면접 좀 해줘", "모의 면접 해볼래", "면접 연습 해보고 싶어", "모의 면접 보고 싶은데",
    "모의면접 시작할게요", "면접 대비로 모의 면접 시작해 줘", "모의 면접 보고 싶다", "면접 연습 시작하고 싶습니다",
  ],
  chat: [
    "모의 면접 좀 하지 말아줘", "모의 면접 해보고 싶지 않아요", "면접 연습을 하고 싶다면 어떻게 해?", "모의 면접 보고 싶은데 어떻게 준비해?",
    "면접 대비로 모의 면접 시작하는 방법 알려줘", "여기서 어떻게 모의 면접 시작해?",
    "면접을 시작할 때 인사하는 법 알려줘", "모의 면접을 준비하는 방법 설명해 줘",
    "로드맵을 면접에서 물어보면 어떻게 답해?", "성장 로드맵 작성 경험을 이력서에 어떻게 써?", "공고 찾아줘",
  ],
};

test("가장 최근 자료를 기준으로 삼고 명시한 자료가 우선한다", () => {
  const posting = { posting_id: "a" };
  const chat = [{ data: { posting } }, { note: "분석했어요" }];
  assert.equal(interviewPosting(chat, "이거에 맞는 면접준비해줘"), posting);
  for (const text of ["작업물로 면접 준비해줘", "내 정보로 면접 연습해줘", "내 이력서로 면접 시작해줘"])
    assert.equal(interviewPosting(chat, text), null, text);
  for (const text of ["이 공고랑 내 이력서로 면접 연습해줘", "이 공고로 이력서 기반 면접 시작해줘",
    "내 포트폴리오로 이 공고 면접 준비해줘", "이 공고와 내 정보로 면접 연습해줘"]) {
    assert.equal(interviewRequest(text), true, text);
    assert.equal(interviewPosting(chat, text), posting, text);
    assert.equal(interviewPosting([], text), null, text);
  }
  for (const text of ["다른 공고로 면접 준비해줘", "이 공고 말고 내 이력서로 면접 연습해줘", "이 공고 없이 내 정보로 면접 시작해줘"])
    assert.equal(interviewPosting(chat, text), null, text);
  chat.push({ workAdded: true });
  assert.equal(interviewPosting(chat, "이걸로 면접 준비해줘"), null);
  assert.equal(interviewPosting(chat, "이 공고로 면접 준비해줘"), posting);
});

test("긍정 답변은 직전의 작업물 면접 제안에만 연결한다", () => {
  const offer = { choose: true, practice: true, offeredPractice: true };
  for (const value of ["네", "응 부탁해", "좋아요!", "응 해줘"]) {
    assert.equal(interviewReply(offer, value), "works");
    assert.equal(interviewReply({ ...offer, offeredPractice: false }, value), null);
    assert.equal(interviewReply({ action: { type: "check_github" } }, value), null);
  }
  assert.equal(interviewReply(offer, "아니요"), "cancel");
  for (const text of ["다음에 할게요", "됐어요", "취소해줘"]) {
    assert.equal(interviewReply({ choose: true, offeredPractice: false }, text), "cancel");
    assert.equal(interviewReply({ action: {} }, text), null);
  }
  assert.equal(interviewReply(offer, "응 근데 면접은 어떻게 해?"), null);
  assert.equal(interviewReply({ ...offer, offeredPractice: false }, "작업물로 할게"), "works");
  assert.equal(interviewReply(offer, "내 정보로 할게요"), "works");
});

test("화면 요청만 바로가기로 연결하고 상담이나 구체적인 검색 문장은 유지한다", () => {
  for (const [text, key] of [
    ["맞춤 공고 보여줘", "discover"], ["맞춤 공고 추천해 주세요!", "discover"],
    ["이력서 좀 봐줘", "review"], ["이력서 검토 부탁해", "review"], ["이력서 진단해줘", "review"],
    ["저장한 공고 보여줄래?", "saved"], ["내 이력서 열어줘", "me"], ["내 정보 열어줘", "me"], ["진단하기 열어줘", "review"],
    ["포트폴리오 연동 열어줘", "me"], ["내 포트폴리오 보여줘", "me"],
    ["이력서 진단 열어줘", "review"], ["이력서 진단해 줄 수 있어?", "review"],
    ["이력서 관리 열어줘", "me"], ["공고 직접 분석 열어줘", "job"], ["공고 찾기 열어줘", "jobs"],
  ]) assert.equal(menuRequest(text), key, text);
  for (const text of ["이력서 진단은 어떻게 시작해?", "맞춤 공고 추천 기준 좀 설명해줘",
    "공고 직접 분석 어떻게 해?", "이력서 관리 팁 알려줘", "모의 지원함 보여줘", "이력서 진단하지 말아줘", "이력서 검토 방법 알려줘", "서울 백엔드 공고 찾아줘", "지원서\n이력서 검토해줘"])
    assert.equal(menuRequest(text), null, text);
});

test("나에게 맞는 공고를 묻는 말은 맞춤 공고로 연결하고 조건 검색과 설명 요청은 대화에 남긴다", () => {
  for (const text of ["공고 추천해줘", "공고 추천", "채용 공고 좀 추천해 주세요", "공고 추천 부탁해요", "공고 추천해 줄 수 있어?",
    "나한테 맞는 공고 추천해줘", "저에게 잘 맞는 공고 찾아주세요", "나한테 맞는 공고 있어?",
    "내 포트폴리오에 맞는 공고 추천해줘", "내 포트폴리오로 공고 찾아줘", "이력서 보고 공고 추천해줘", "내 이력서로 공고 추천해줘",
    "공고 추천 부탁드려요", "공고 추천 부탁", "공고 추천해 주시겠어요?", "공고 추천해 주실 수 있을까요?", "공고 추천받고 싶어요",
    "나랑 맞는 공고 추천해줘", "내게 맞는 공고 추천해줘", "내 이력에 맞는 공고 추천해줘", "내 스펙에 맞는 공고 추천해줘", "나에게 맞는 공고",
    "제 경험을 바탕으로 공고 추천해 주세요", "추천 공고", "추천 공고 열어줘", "추천 공고 보고 싶어", "추천 공고 보여줘", "맞춤 공고", "맞춤 공고 찾아줘", "맞춤 공고 추천해 줄래?"])
    assert.equal(menuRequest(text), "discover", text);
  for (const text of ["추천해줘", "공고", "공고 열어줘", "공고 보고 싶어", "경력 공고 추천해줘", "공고 추천받은 적 있어", "공고 찾아줘", "공고 보여줘", "공고 있어?", "백엔드 공고 추천해줘", "당근 공고 추천해줘", "공고 추천 기준 알려줘",
    "공고 추천은 어떻게 해?", "공고 추천하지 마", "포트폴리오 추천해줘", "공고에 맞는 포트폴리오 추천해줘", "이력서에 맞는 공고인지 봐줘",
    "나한테 맞는 공고가 뭔지 어떻게 알아?", "자격 요건\n공고 추천해줘"])
    assert.equal(menuRequest(text), null, text);
});

for (const [route, phrases] of Object.entries(examples)) {
  for (const phrase of phrases) {
    test(phrase, () => {
      assert.equal(roadmapRequest(phrase), route === "roadmap");
      assert.equal(interviewRequest(phrase), route === "interview");
    });
  }
}

test("띄어쓰기와 존댓말을 허용하고 설명·부정·여러 줄은 실행하지 않는다", () => {
  for (const text of ["면접 준비해주라", "면접 준비 부탁할게", "면접 연습 부탁할게요"])
    assert.ok(interviewRequest(text), text);
  for (const phrase of ["저에게 맞는 취업 로드맵 추천해 주세요!", "나에게 맞는 성장 로드맵 보여 줄래?"])
    assert.ok(roadmapRequest(phrase), phrase);
  for (const phrase of ["모의 면접 시작해", "모의 면접 열어", "기술면접 봐 주세요.", "모의 면접 연습을 부탁드립니다", "면접 연습할래요", "모의 면접 시작하고 싶어"])
    assert.ok(interviewRequest(phrase), phrase);
  for (const phrase of ["모의 면접 열어 보는 방법 알려줘", "면접 시작하지 말아줘", "면접 연습 방법 추천해줘", "지원동기\n모의 면접 시작", "면접 연습을 어떻게 시작해?"])
    assert.ok(!interviewRequest(phrase), phrase);
});
