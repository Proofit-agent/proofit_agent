export const fields = [
  ["positions", "희망 직무", "브랜드 마케팅, 콘텐츠 기획"],
  ["locations", "근무 지역", "서울, 부산, 원격"],
  ["seniority", "경력 단계", "신입, 주니어"],
  ["employment", "고용 형태", "인턴, 전일제"],
];

export function preferences(data) {
  const result = {};
  for (const [key, label] of fields) {
    const terms = data.get(key).normalize("NFKC").split(",").map(s => s.trim().replace(/\s+/g, " ")).filter(Boolean);
    if (key === "positions" && !terms.length) throw Error("희망 직무를 한 가지 이상 입력해 주세요.");
    if (terms.length > 6 || terms.some(t => [...t].length > 60 || /\p{C}/u.test(t)))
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
