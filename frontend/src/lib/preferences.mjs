export const fields = [
  ["positions", "희망 직무"],
  ["locations", "근무 지역"],
  ["seniority", "경력 단계"],
  ["employment", "고용 형태"],
];
export const MAX_TERMS = 6;

// 드롭박스에 보일 값. 영문 공고 제목은 서버가 동의어로 찾는다(backend/app/services/preferences.py).
// 새 공고는 국내 개발 직군만 모으므로(developer_jobs.py) 다른 직군은 넣지 않는다. 직접 적으면 예전에 저장된 공고에서 찾는다
export const choices = {
  positions: [
    ["개발", [["백엔드"], ["프론트엔드"], ["풀스택"], ["모바일"], ["소프트웨어 엔지니어"], ["데브옵스", "인프라·DevOps"], ["보안"]]],
    ["AI·데이터", [["머신러닝", "AI·머신러닝"], ["데이터 엔지니어"]]],
  ],
  locations: [["", [["서울"], ["판교", "판교·성남"], ["부산"], ["원격", "원격 근무"]]]],
  seniority: [["", [["신입"], ["주니어"], ["시니어"], ["스태프", "스태프(Staff)"], ["리드", "리드(Lead)"]]]],
  employment: [["", [["정규직", "정규직·전일제"], ["계약직"], ["인턴"], ["시간제", "시간제·파트타임"]]]],
};

// 목록에 없는 값(직접 적었거나 예전에 저장한 조건)도 빼거나 다시 고를 수 있게 따로 묶어 보인다
export function groupsFor(key, values) {
  const groups = choices[key].map(([title, options]) => [title, options.map(([value, text]) => [value, text || value])]);
  const known = new Set(groups.flatMap(([, options]) => options.map(([value]) => value)));
  const own = values.filter(v => !known.has(v));
  return own.length ? [...groups, ["직접 추가", own.map(v => [v, v])]] : groups;
}

export function choiceName(key, value) {
  return choices[key].flatMap(([, options]) => options).find(([v]) => v === value)?.[1] || value;
}

export function preferences(data) {
  const result = {};
  for (const [key, label] of fields) {
    const terms = data.get(key).normalize("NFKC").split(",").map(s => s.trim().replace(/\s+/g, " ")).filter(Boolean);
    if (key === "positions" && !terms.length) throw Error("희망 직무를 한 가지 이상 골라 주세요.");
    if (terms.length > MAX_TERMS || terms.some(t => [...t].length > 60 || /\p{C}/u.test(t)))
      throw Error(label + " 항목은 최대 6개까지, 각각 60자 이내로 적어 주세요.");
    result[key] = terms;
  }
  return result;
}

export const proof = {
  confirmed: "작업물에서 확인됨",
  partial: "일부만 확인됨",
  self_reported: "본인 진술만 있음",
  unverified: "등록 자료에서 아직 확인되지 않음",
};
