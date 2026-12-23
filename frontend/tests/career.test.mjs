import test from "node:test";
import assert from "node:assert/strict";
import { category, facetGroups, linkProblem, loadFilters, matching, notionLink, saveFilters } from "../src/lib/career.mjs";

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

test("드롭박스 선택지는 공고 수와 함께 묶고, 기타와 안 적힌 값은 맨 뒤에 둔다", () => {
  const more = [...jobs, { company: "D", position: "Software Engineer" }, { company: "E", position: "Brand Marketing" }, { company: "F", position: "총무" }];
  assert.deepEqual(facetGroups(more, "role", ["풀스택"]), [
    ["개발", [["모바일", "모바일", 1], ["백엔드", "백엔드", 1], ["풀스택", "풀스택", 0], ["AI·데이터", "AI·데이터", 1], ["개발 기타", "개발 기타", 1]]],
    ["개발 외", [["마케팅", "마케팅", 1], ["기타", "기타", 1]]],
  ]);
  assert.deepEqual(facetGroups(jobs, "employment"), [["", [["풀타임", "풀타임", 1], ["미표기", "공고에 안 적힘", 2]]]]);
  assert.deepEqual(facetGroups([], "role"), []);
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

test("체크한 필터는 다시 불러오고 초기화하면 지운다", () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const store = new Map();
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: k => store.delete(k),
  } });
  try {
    assert.deepEqual(loadFilters(), {});
    saveFilters({ role: ["AI·데이터"], location: ["서울"] });
    assert.deepEqual(loadFilters(), { role: ["AI·데이터"], location: ["서울"] });
    const [key] = store.keys();
    saveFilters({ role: [] });
    assert.equal(store.size, 0);
    for (const broken of ["{", '{"role":"서울","other":["x"]}']) {
      store.set(key, broken);
      assert.deepEqual(loadFilters(), {});
    }
  } finally {
    if (original) Object.defineProperty(globalThis, "localStorage", original);
    else delete globalThis.localStorage;
  }
});

test("Notion은 HTTPS 페이지 주소만 등록", () => {
  for (const url of ["https://www.notion.so/page", "https://team.notion.site/", "https://notion.com/page"])
    assert.equal(notionLink(" " + url), url);
  for (const url of ["https://notion.so", "http://team.notion.site/a", "https://notion.so.example.org/a",
    "https://user@notion.so/page", "javascript:alert(1)", ""]) assert.equal(notionLink(url), "");
});

test("본문을 읽을 수 없는 링크는 어디에 등록할지 알린다", () => {
  assert.match(linkProblem("https://team.notion.site/a"), /PDF/);
  assert.match(linkProblem("https://github.com/me/app"), /GitHub에서 등록/);
  for (const url of ["https://me.github.io/", "https://velog.io/@me", ""]) assert.equal(linkProblem(url), "");
});
