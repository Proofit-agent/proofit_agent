const roles = [
  ["모바일", /android|ios\b|mobile|모바일/i],
  ["프론트엔드", /front[ -]?end|프론트/i],
  ["백엔드", /back[ -]?end|서버|백엔드/i],
  ["풀스택", /full[ -]?stack|풀스택/i],
  ["AI·데이터", /\b(ai|ml|data|llm|nlp)\b|machine learning|데이터|인공지능/i],
  ["인프라·보안", /devops|sre\b|cloud|infra|security|보안|인프라/i],
  ["디자인", /design|디자인/i],
  ["기획·PM", /product manager|기획|\bpm\b/i],
  ["마케팅", /marketing|마케팅/i],
  ["개발 기타", /engineer|developer|개발/i],
];

export const facets = { role: "직무", company: "기업", location: "근무 지역", seniority: "경력", employment: "고용 형태" };

const aliases = { seoul: "서울", busan: "부산", "full time": "풀타임", "part time": "파트타임" };
// 고용 형태에서만 인턴 표기를 하나로 묶는다. 경력의 Intern은 그대로 둔다.
const employment = { intern: "인턴", internship: "인턴" };

export function category(job, key) {
  if (key === "role") return roles.find(([, rule]) => rule.test(job.position))?.[0] || "기타";
  const value = job[key]?.trim() || "미표기";
  if (key === "company") return value;
  const name = value.toLowerCase().replaceAll("-", " ");
  return (key === "employment" && employment[name]) || aliases[name] || value;
}

const others = ["디자인", "기획·PM", "마케팅", "기타"]; // 개발이 아닌 직무
const last = ["개발 기타", "기타", "미표기"];

// 드롭박스에 보일 [[묶음, [[값, 이름, 공고 수], ...]], ...]. 고른 값은 지금 목록에 없어도 뺄 수 있게 남긴다
export function facetGroups(jobs, key, values = []) {
  const counts = new Map(values.map(v => [v, 0]));
  for (const job of jobs) counts.set(category(job, key), (counts.get(category(job, key)) || 0) + 1);
  const options = [...counts].sort(([a], [b]) => last.indexOf(a) - last.indexOf(b) || a.localeCompare(b, "ko"))
    .map(([value, count]) => [value, value === "미표기" ? "공고에 안 적힘" : value, count]);
  if (key !== "role") return [["", options]];
  const inOthers = ([value]) => others.includes(value);
  return [["개발", options.filter(o => !inOthers(o))], ["개발 외", options.filter(inOthers)]].filter(([, list]) => list.length);
}

export function matching(jobs, query, selected) {
  const term = query.trim().toLowerCase();
  return jobs.filter(job => [job.company, job.position].join(" ").toLowerCase().includes(term)
    && Object.entries(selected).every(([key, values]) => !values.length || values.includes(category(job, key))));
}

// 공고 찾기에서 체크한 조건은 패널을 닫거나 새로고침해도 남도록 브라우저에 저장한다.
const FILTERS = "proofit-job-filters";

export function loadFilters() {
  try {
    const saved = JSON.parse(localStorage.getItem(FILTERS)) || {};
    return Object.fromEntries(Object.keys(facets)
      .filter(key => Array.isArray(saved[key]))
      .map(key => [key, saved[key].filter(v => typeof v === "string")]));
  } catch {
    return {}; // 저장소를 쓸 수 없거나 값이 깨진 경우
  }
}

export function saveFilters(selected) {
  try {
    if (Object.values(selected).some(values => values.length)) localStorage.setItem(FILTERS, JSON.stringify(selected));
    else localStorage.removeItem(FILTERS);
  } catch { /* 저장소를 쓸 수 없으면 이번 화면에서만 유지 */ }
}

// 본문을 읽을 수 없거나 다른 곳에서 등록해야 하는 링크면 안내 문구를, 아니면 빈 값을 돌려준다
export function linkProblem(input) {
  if (notionLink(input)) return "Notion은 아직 링크로 본문을 읽지 못해요. PDF로 내보내 파일로 등록해 주세요.";
  if (/^(https?:\/\/)?(www\.)?github\.com(\/|$)/i.test(input.trim())) return "GitHub 주소는 포트폴리오 연동의 GitHub에서 등록해 주세요.";
  return "";
}

export function notionLink(input) {
  try {
    const url = new URL(input.trim());
    if (url.protocol === "https:" && !url.username && !url.password && !url.port &&
        /(^|\.)notion\.(so|site|com)$/.test(url.hostname) &&
        (url.pathname !== "/" || url.hostname.endsWith(".notion.site"))) return url.href;
  } catch { /* 입력 중인 주소 */ }
  return "";
}
