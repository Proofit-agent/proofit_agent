import assert from "node:assert/strict";
import test from "node:test";
import { fileType, nextDraft, typedDraft } from "../src/lib/resume.mjs";

const saved = { body: "경력 3년", revision: "r1", file_name: "이력서.pdf" };

test("글이나 파일이 저장본과 다를 때만 저장할 이력서로 본다", () => {
  assert.equal(nextDraft(null, saved, { text: "경력 3년", file: "이력서.pdf" }), null);
  assert.deepEqual(nextDraft(null, saved, { text: "경력 3년", file: "최종.docx" }),
    { text: "경력 3년", file: "최종.docx", warning: "", base: "r1" });
  assert.equal(nextDraft(null, { ...saved, file_name: null }, { text: "경력 3년", file: null }), null);
  assert.equal(nextDraft(null, { body: "경력 3년", revision: "r1" }, { text: "경력 3년" }), null);
});

test("고치는 동안 저장본이 바뀌면 처음 바탕을 유지하고 글이 같아도 지우지 않는다", () => {
  const old = { text: "경력 4년", file: null, base: "r0" };
  assert.equal(nextDraft(old, saved, { text: "경력 5년", file: null }, true).base, "r0");
  assert.equal(nextDraft(old, saved, { text: "경력 3년", file: "이력서.pdf" }, true).text, "경력 3년");
});

test("글을 고치면 파일 이름을 유지하고, 모두 지우면 이름과 안내를 함께 뺀다", () => {
  const picked = nextDraft(null, saved, { text: "경력 4년", file: "새 이력서.pdf", warning: "2쪽을 읽지 못했어요." });
  assert.deepEqual(typedDraft(picked, saved, "경력 5년"), { ...picked, text: "경력 5년" });
  const cleared = typedDraft(picked, saved, " ");
  assert.deepEqual([cleared.file, cleared.warning], [null, ""]);
  assert.equal(typedDraft(cleared, saved, "새로 쓴 글").file, null);
});

test("잘라냈다가 저장본과 같은 글로 되돌리면 고친 것이 없다", () => {
  assert.equal(typedDraft(typedDraft(null, saved, ""), saved, "경력 3년"), null);
  const old = { text: "", file: null, base: "r0" };
  assert.equal(typedDraft(old, saved, "경력 3년", true).file, null); // 저장본이 바뀐 동안에는 그대로 둔다
});

test("긴 파일 이름은 확장자를 남기고, 읽지 못한 쪽 안내를 함께 둔다", () => {
  const draft = nextDraft(null, saved, { text: "글", file: "가".repeat(250) + ".pdf", warning: "2쪽을 읽지 못했어요." });
  assert.equal(draft.file.length, 200);
  assert.equal(fileType(draft.file), "PDF");
  assert.equal(draft.warning, "2쪽을 읽지 못했어요.");
  const emoji = nextDraft(null, saved, { text: "글", file: "😀".repeat(250) + ".pdf" }).file;
  assert.equal(emoji, "😀".repeat(196) + ".pdf"); // 서버처럼 글자 수로 센다
  assert.equal(nextDraft(null, saved, { text: "경력 3년", file: " 이력서.pdf " }), null);
});

test("파일 형식을 이름에서 읽는다", () => {
  assert.deepEqual(["a.PDF", "b.docx", "c.md", "이력서", null, "d.pdf.exe"].map(fileType), ["PDF", "DOCX", "MD", "", "", ""]);
});
