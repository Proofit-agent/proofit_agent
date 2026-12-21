import test from "node:test";
import assert from "node:assert/strict";
import { roadmapRequest, withPosting } from "../src/lib/chat.mjs";

test("성장 로드맵 요청만 저장 공고에 연결한다", () => {
  for (const input of ["저장한 공고 기준으로 로드맵 보여줘", "성장 로드맵 보여줘", "로드맵", "저장한 공고로 성장 로드맵 만들어줘"])
    assert.ok(roadmapRequest(input));
  for (const input of ["성장 로드맵 작성 경험을 이력서에 어떻게 써?", "로드맵을 면접에서 물어보면 어떻게 답해?", "이력서에 성장 로드맵을 넣을까?", "로드맵\n채용 요건", "면접 질문 만들어줘"])
    assert.ok(!roadmapRequest(input));
});

test("로드맵에서 공고를 열어도 로드맵은 남고 같은 공고는 한 번만 보인다", () => {
  const card = (posting_id, version) => ({ data: { posting: { posting_id, version } } });
  const chat = [card("a", 1), { mine: "로드맵" }, { roadmap: true }, card("b", 1)];
  assert.deepEqual(withPosting(chat, card("a", 2).data),
    [{ mine: "로드맵" }, { roadmap: true }, card("b", 1), card("a", 2)]);
  assert.equal(chat.length, 4);
});
