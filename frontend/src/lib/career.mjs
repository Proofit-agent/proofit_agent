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

export function matching(jobs, query, selected) {
  const term = query.trim().toLowerCase();
  return jobs.filter(job => [job.company, job.position].join(" ").toLowerCase().includes(term)
    && Object.entries(selected).every(([key, values]) => !values.length || values.includes(category(job, key))));
}

export function practiceNotes(answer, sources) {
  const notes = [];
  const words = answer.match(/[a-zA-Z][a-zA-Z0-9+#.]{1,}|[가-힣]{2,}/g) || [];
  const shared = [...new Set(words.filter(w => sources.some(s => s.excerpt.toLowerCase().includes(w.toLowerCase()))))];
  if (shared.length) notes.push("연결된 자료에도 나온 표현 · " + shared.slice(0, 4).join(", ") + " (성과 검증과는 별개예요.)");
  else notes.push("답변과 연결된 본인 자료에서 공통 표현을 찾지 못했어요. 직접 만든 결과물이나 사례를 들어 보세요.");
  if (!/제가|저는|직접|담당|맡|본인|\bI\b/i.test(answer)) notes.push("팀의 역할과 내가 직접 맡은 부분을 구분해 주세요.");
  if (!/때문|이유|위해|대신|고려|선택|because/i.test(answer)) notes.push("그 방법을 선택한 이유나 비교한 대안을 덧붙여 보세요.");
  if (/\d/.test(answer)) notes.push("수치의 기준과 측정 방법을 원자료에서 확인해 주세요.");
  if (notes.length === 1) notes.push("같은 문제를 다시 만난다면 무엇을 바꿀지도 설명해 보세요.");
  return notes;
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
