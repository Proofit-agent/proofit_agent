import test from "node:test";
import assert from "node:assert/strict";
import { interviewRequest, roadmapRequest } from "../src/lib/chat.mjs";

const examples = {
  roadmap: [
    "로드맵 보여줘", "저장한 공고 기준으로 로드맵 보여줘", "내 성장 로드맵을 만들어줘",
    "나한테 맞는 학습 로드맵 추천해줘", "성장 로드맵 짜 줘",
  ],
  interview: [
    "모의 면접 시작해 줘", "심층 면접 하자", "면접 질문 연습하고 싶어", "면접 연습 부탁해", "기술 면접 봐줘",
    "모의 면접 좀 해줘", "모의 면접 해볼래", "면접 연습 해보고 싶어", "모의 면접 보고 싶은데",
    "모의면접 시작할게요", "면접 대비로 모의 면접 시작해 줘",
  ],
  chat: [
    "모의 면접 좀 하지 말아줘", "모의 면접 해보고 싶지 않아요", "모의 면접 보고 싶은데 어떻게 준비해?",
    "면접 대비로 모의 면접 시작하는 방법 알려줘", "여기서 어떻게 모의 면접 시작해?",
    "면접을 시작할 때 인사하는 법 알려줘", "모의 면접을 준비하는 방법 설명해 줘",
    "로드맵을 면접에서 물어보면 어떻게 답해?", "성장 로드맵 작성 경험을 이력서에 어떻게 써?", "공고 찾아줘",
  ],
};

for (const [route, phrases] of Object.entries(examples)) {
  for (const phrase of phrases) {
    test(phrase, () => {
      assert.equal(roadmapRequest(phrase), route === "roadmap");
      assert.equal(interviewRequest(phrase), route === "interview");
    });
  }
}

test("띄어쓰기와 존댓말을 허용하고 설명·부정·여러 줄은 실행하지 않는다", () => {
  for (const phrase of ["저에게 맞는 취업 로드맵 추천해 주세요!", "나에게 맞는 성장 로드맵 보여 줄래?"])
    assert.ok(roadmapRequest(phrase), phrase);
  for (const phrase of ["모의 면접 시작해", "모의 면접 열어", "기술면접 봐 주세요.", "모의 면접 연습을 부탁드립니다", "면접 연습할래요", "모의 면접 시작하고 싶어"])
    assert.ok(interviewRequest(phrase), phrase);
  for (const phrase of ["모의 면접 열어 보는 방법 알려줘", "면접 시작하지 말아줘", "면접 연습 방법 추천해줘", "지원동기\n모의 면접 시작", "면접 연습을 어떻게 시작해?"])
    assert.ok(!interviewRequest(phrase), phrase);
});
