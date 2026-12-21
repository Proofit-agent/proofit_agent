// 포트폴리오 제안(#142). POST portfolio-review 응답을 화면 문구로 바꾼다.
export const kinds = {
  lead: "앞세울 작업물",
  undocumented: "빠뜨린 경험",
  emphasize: "강조할 점",
  trim: "줄일 것",
  new_work: "새로 만들 작업물",
  back_up: "증명 보강",
};
export const levels = { required: "필수", preferred: "우대", tech: "사용 기술" };
export const evidenceKinds = { commit: "커밋", pr: "PR", til: "본인 기록" };

// 같은 종류는 한 묶음으로. 순서는 kinds를 따르고, 모르는 종류는 보여 주지 않는다
export function grouped(suggestions) {
  return Object.entries(kinds)
    .map(([kind, label]) => ({ kind, label, items: suggestions.filter((s) => s.kind === kind) }))
    .filter((group) => group.items.length);
}

export function basis(review) {
  return review.has_document
    ? "등록한 제출용 포트폴리오와 내 작업물을 이 공고 요건에 맞춰 봤어요."
    : "내 작업물을 이 공고 요건에 맞춰 봤어요. 제출용 포트폴리오를 등록하면 빠뜨린 경험과 고칠 곳도 찾아 드려요.";
}

// 예전 버전 메시지에서 눌러도 서버는 지금 저장된 공고로 답한다
export function versionNote(posting, review) {
  return posting.version === review.posting_version ? ""
    : `이 메시지는 공고 v${posting.version}이에요. 제안은 최신 공고 v${review.posting_version}을 기준으로 만들었어요.`;
}

export const safeUrl = (url) => (url?.startsWith("https://") ? url : null);
