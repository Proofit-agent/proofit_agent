const gates = { met: "필수 조건 충족", unmet: "서류에 적힌 값이 필수 조건보다 낮음", check: "추가 확인 필요", none: "필수 조건 미표기" };
const next = {
  met: "지원 준비를 시작해 보세요. 제출 전 원문 조건을 다시 확인하세요.",
  unmet: "미달로 표시된 조건과 서류의 값을 확인하고 지원 전략을 다시 검토하세요.",
  check: "부족한 근거를 이력서나 포트폴리오에 구체적으로 적어 보세요.",
  none: "공고 원문에서 필수 조건을 확인해 주세요.",
};

export function summary(a) {
  const count = a.required_total ? " · 필수 " + a.required_total + "개 중 " + a.required_met + "개 충족" : "";
  const preferred = a.preferred_percent == null ? "" : " · 우대 " + a.preferred_percent + "%";
  return gates[a.gate] + count + preferred;
}

export function guidance(a, previous) {
  if (previous && a.preferred_percent != null && previous.preferred_percent != null &&
      a.preferred_percent > previous.preferred_percent && a.gate === previous.gate && a.gate === "met")
    return "새로 충족한 우대 조건과 관련된 경험을 포트폴리오 앞부분에 강조해 보세요.";
  return next[a.gate];
}
