import assert from "node:assert/strict";
import test from "node:test";
import { MAX_MESSAGES, actionLabels, chatBody, chatRooms, interviewRequest, outgoing, savedMessages, replaceWithPosting, withoutRoom, withPosting, withSource } from "../src/lib/chat.mjs";

const said = (role, content) => ({ say: { role, content } });

test("대화 메시지만 보내고 분석 결과와 안내는 빼다", () => {
  const chat = [said("user", "안녕"), { note: "작업물 1건을 추가했어요." }, { data: {} }, said("assistant", "네")];
  assert.deepEqual(outgoing(chat, "공고 보여 줘"), [
    { role: "user", content: "안녕" },
    { role: "assistant", content: "네" },
    { role: "user", content: "공고 보여 줘" },
  ]);
});

test("공고 대화방이면 본문 없이 공고 ID만 함께 보낸다", () => {
  const messages = [{ role: "user", content: "우대 사항이 뭐야?" }];
  assert.deepEqual(chatBody(messages, { posting_id: "p1", raw_text: "원문" }), { messages, posting_id: "p1" });
  assert.deepEqual(chatBody(messages, null), { messages });
});

test("저장된 대화를 다시 보여 주고 이어지는 질문에 함께 보낸다", () => {
  const history = [{ role: "user", content: "우대는?" }, { role: "assistant", content: "SQL이에요." }];
  const chat = savedMessages(history);
  assert.deepEqual(chat.map((m) => m.mine || m.note), ["우대는?", "SQL이에요."]);
  assert.deepEqual(outgoing(chat, "더 알려 줘"), [...history, { role: "user", content: "더 알려 줘" }]);
});

test("다른 공고에서 나눈 말은 보내지 않고, 공고 없이 나눈 말은 이어서 보낸다", () => {
  const chat = [said("user", "신입이에요"), { ...said("user", "A 질문"), room: "a" }, { ...said("user", "B 질문"), room: "b" }];
  const sent = (room) => outgoing(chat, "끝", room).map((m) => m.content);
  assert.deepEqual(sent({ posting_id: "b" }), ["신입이에요", "B 질문", "끝"]);
  assert.deepEqual(sent(null), ["신입이에요", "끝"]);
});

test("화면을 남긴 채 공고를 바꾸면 그 공고의 저장된 대화를 한 번만 보여 준다", () => {
  const data = { posting: { posting_id: "b" } };
  const history = [{ role: "user", content: "B 질문" }];
  const chat = [{ roadmap: true }, { ...said("user", "A 질문"), room: "a" }, { data }, ...savedMessages(history, "b")];
  const moved = withPosting(chat, data, history);
  assert.deepEqual(moved.map((m) => m.roadmap ? "로드맵" : m.data ? "공고" : m.say.content), ["로드맵", "A 질문", "공고", "B 질문"]);
  assert.equal(withPosting(chat, data).length, 4); // 같은 대화방이면 대화를 그대로 둔다
  const interview = { note: "면접을 시작해요.", interview: data.posting, room: "b" };
  assert.ok(withPosting([interview, ...chat], data, history).includes(interview)); // 저장하지 않는 말은 지우지 않는다
});

test("대화를 지우면 그 공고에서 나눈 말과 카드만 빠지고 다시 보내지 않는다", () => {
  const data = { posting: { posting_id: "a" } };
  const chat = [{ ...said("user", "공고 없이 한 말") }, { data }, { ...said("user", "A 질문"), room: "a" }, { ...said("user", "B 질문"), room: "b" }];
  const left = withoutRoom(chat, "a");
  assert.deepEqual(left, [chat[0], chat[3]]);
  assert.deepEqual(withoutRoom([{ mine: "진단하기 열어줘", room: "a" }, { note: "진단할 공고를 골라 주세요.", room: "a" }], "a"), []);
  assert.deepEqual(outgoing(left, "끝", { posting_id: "a" }).map((m) => m.content), ["공고 없이 한 말", "끝"]);
});

test("대화를 지운 공고는 사이드바에서 빠지고 다음 공고가 채운다", () => {
  const posts = ["a", "b", "c", "d", "e", "f"].map((posting_id) => ({ posting_id }));
  assert.deepEqual(chatRooms(posts, []).map((p) => p.posting_id), ["a", "b", "c", "d", "e"]);
  assert.deepEqual(chatRooms(posts, ["b"]).map((p) => p.posting_id), ["a", "c", "d", "e", "f"]);
});

test("저장된 대화를 읽지 못해도 공고는 보여 주고 알린다", () => {
  const data = { posting: { posting_id: "b" } };
  const opened = replaceWithPosting([], data, false, null);
  assert.equal(opened[0].data, data);
  assert.match(opened[1].note, /불러오지 못했어요/);
  const kept = withPosting([{ ...said("user", "B 질문"), room: "b" }], data, null);
  assert.equal(kept[0].say.content, "B 질문");
});

test("최근 메시지만 서버 한도 안에서 보낸다", () => {
  const chat = Array.from({ length: 30 }, (_, i) => said(i % 2 ? "assistant" : "user", "m" + i));
  const messages = outgoing(chat, "마지막");
  assert.equal(messages.length, MAX_MESSAGES);
  assert.deepEqual(messages.at(-1), { role: "user", content: "마지막" });
  const big = [said("user", "가".repeat(30000)), said("assistant", "네"), said("user", "나".repeat(30000))];
  const trimmed = outgoing(big, "다");
  assert.ok(trimmed.reduce((n, m) => n + m.content.length, 0) <= 60000);
  assert.deepEqual(trimmed.at(-1), { role: "user", content: "다" });
});

test("행동의 원문은 보낸 사용자 메시지에서 그대로 꺼낸다", () => {
  const messages = [
    { role: "user", content: "공고 원문" },
    { role: "assistant", content: "답" },
  ];
  assert.equal(withSource({ type: "analyze_posting", source_index: 0 }, messages).source, "공고 원문");
  assert.equal(withSource({ type: "add_til", source_index: 1 }, messages).source, "");
  assert.equal(withSource({ type: "add_til", source_index: 9 }, messages).source, "");
  assert.equal(withSource(null, messages), null);
});

test("모든 행동에 버튼 이름이 있다", () => {
  for (const type of ["analyze_posting", "find_postings", "add_til", "add_portfolio", "add_github", "check_github"])
    assert.ok(actionLabels[type], type);
});

test("공고나 작업물을 가리키는 면접 준비 요청과 정보 질문을 구분한다", () => {
  for (const text of ["이거에 맞는 면접준비해줘", "이거에 맞는 면접 준비해줘", "이 공고로 면접을 준비해 주세요!",
    "이걸로 면접 준비 도와줘", "면접 준비하고 싶어", "면접 준비해줄 수 있어?"])
    assert.equal(interviewRequest(text), true, text);
  for (const text of ["면접 준비 방법 알려줘", "면접 준비 체크리스트 만들어줘", "면접 준비는 어떻게 해?", "면접 준비해줘\n자격요건"])
    assert.equal(interviewRequest(text), false, text);
});

test("짧은 모의 면접 요청만 AI 심층 면접으로 잇는다", () => {
  for (const text of ["모의 면접 시작", "모의면접 해줘", "AI 심층 면접 하고 싶어", "면접 연습하자", "면접 질문 연습 시작", "면접 볼래"])
    assert.equal(interviewRequest(text), true, text);
  for (const text of ["모의 면접은 어떻게 진행돼?", "면접 질문 알려줘", "이력서 진단해줘", "모의 면접 시작 ".repeat(10)])
    assert.equal(interviewRequest(text), false, text);
});

test("공고를 바꿔 열면 아직 보지 않은 다른 공고의 소식만 남긴다", () => {
  const data = (posting_id) => ({ posting: { posting_id } });
  const a = { news: true, alert: { posting_id: "a" } }, b = { news: true, alert: { posting_id: "b" } };
  const resume = { news: true, note: "서류 비교" };
  const chat = [{ note: "안내" }, a, b, resume];
  assert.deepEqual(replaceWithPosting(chat, data("a"), true), [b, resume, { data: data("a") }]);
  assert.deepEqual(replaceWithPosting(chat, data("a"), false), [{ data: data("a") }]);
});
