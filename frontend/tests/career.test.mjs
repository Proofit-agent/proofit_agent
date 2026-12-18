import test from "node:test";
import assert from "node:assert/strict";
import { category, matching, notionLink, practiceNotes } from "../src/lib/career.mjs";

const jobs = [
  { company: "A", position: "Senior Back-end Engineer", location: "Seoul", employment: "Full-time" },
  { company: "B", position: "Android Developer", location: "서울" },
  { company: "C", position: "ML Engineer", location: "Busan" },
];

test("같은 필터는 복수 선택, 다른 필터와 검색은 교집합", () => {
  const selected = { role: ["모바일", "백엔드"], location: ["서울"] };
  assert.deepEqual(matching(jobs, "", selected), jobs.slice(0, 2));
  assert.deepEqual(matching(jobs, "android", selected), [jobs[1]]);
  assert.deepEqual(matching(jobs, "", { ...selected, company: ["C"] }), []);
  assert.equal(category(jobs[2], "role"), "AI·데이터");
});

test("미표기와 초기화", () => {
  assert.deepEqual(matching(jobs, "", { employment: ["미표기"] }), jobs.slice(1));
  assert.deepEqual(matching(jobs, "", { company: [] }), jobs);
});

test("고용 형태의 Intern·Internship·인턴은 한 값으로 묶고 경력과 기업은 그대로 둔다", () => {
  const interns = [
    { company: "Intern", position: "Machine Learning Engineer Intern", employment: "Intern", seniority: "Intern" },
    { company: "D", position: "Backend Internship", employment: "Internship" },
    { company: "E", position: "백엔드 인턴", employment: "인턴" },
  ];
  assert.deepEqual([...new Set(interns.map(j => category(j, "employment")))], ["인턴"]);
  assert.deepEqual(matching(interns, "", { employment: ["인턴"] }), interns);
  assert.equal(category(interns[0], "seniority"), "Intern");
  assert.equal(category(interns[0], "company"), "Intern");
  assert.deepEqual(matching(interns, "", { seniority: ["인턴"] }), []);
});

test("면접은 근거 없는 수치를 승인하지 않고 본인 기여와 출처를 묻는다", () => {
  const notes = practiceNotes("성능 80% 개선", []).join(" ");
  assert.match(notes, /확인/);
  assert.match(notes, /직접/);
  assert.match(notes, /찾지 못했어요/);
  assert.match(practiceNotes("제가 검색을 위해 FastAPI 선택", [{ excerpt: "fastapi" }])[0], /FastAPI/);
});

test("Notion은 HTTPS 페이지 주소만 등록", () => {
  for (const url of ["https://www.notion.so/page", "https://team.notion.site/", "https://notion.com/page"])
    assert.equal(notionLink(" " + url), url);
  for (const url of ["https://notion.so", "http://team.notion.site/a", "https://notion.so.example.org/a",
    "https://user@notion.so/page", "javascript:alert(1)", ""]) assert.equal(notionLink(url), "");
});
