import test from "node:test";
import assert from "node:assert/strict";
import { roadmapRequest } from "../src/lib/chat.mjs";

test("성장 로드맵 요청만 저장 공고에 연결한다", () => {
  for (const input of ["저장한 공고 기준으로 로드맵 보여줘", "성장 로드맵 보여줘", "로드맵", "저장한 공고로 성장 로드맵 만들어줘"])
    assert.ok(roadmapRequest(input));
  for (const input of ["성장 로드맵 작성 경험을 이력서에 어떻게 써?", "로드맵을 면접에서 물어보면 어떻게 답해?", "이력서에 성장 로드맵을 넣을까?", "로드맵\n채용 요건", "면접 질문 만들어줘"])
    assert.ok(!roadmapRequest(input));
});
