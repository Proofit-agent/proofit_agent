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
  if (!review.has_document && !review.order?.length) return "등록한 작업물에서 본인 작업을 찾지 못했어요. 내 정보에서 GitHub, 링크, 파일을 확인해 주세요.";
  return review.has_document
    ? "등록한 GitHub, 링크, 파일을 이 공고 요건에 맞춰 봤어요."
    : "등록한 GitHub를 이 공고 요건에 맞춰 봤어요. 링크나 파일도 등록하면 빠뜨린 경험과 고칠 곳도 찾아 드려요.";
}

const proof = { confirmed: "자료 확인", partial: "일부 확인", self_reported: "본인 진술" };

// 추천 순서. 이 공고의 요건을 보여 주는 작업물만 번호를 매기고, 나머지는 뒤로 둘 것으로 모은다.
// 판단한 뒤에 추가해 아직 비교하지 않은 작업물은 뒤로 두라고 하지 않는다
export function ordered(order = []) {
  const rest = order.filter((w) => !w.requirements.length);
  return {
    front: order.filter((w) => w.requirements.length),
    back: rest.filter((w) => w.compared !== false),
    waiting: rest.filter((w) => w.compared === false),
  };
}

export const shows = (work) =>
  work.requirements.map((r) => `${r.text} (${levels[r.level]} · ${proof[r.status]})`);

// 예전 버전 메시지에서 눌러도 서버는 지금 저장된 공고로 답한다
export function versionNote(posting, review) {
  return posting.version === review.posting_version ? ""
    : `이 메시지는 공고 v${posting.version}이에요. 제안은 최신 공고 v${review.posting_version}을 기준으로 만들었어요.`;
}

export const safeUrl = (url) => (url?.startsWith("https://") ? url : null);
