// 경험 카드(#87)에 보여줄 값. GET works 응답 한 건을 받아 화면 문구로 바꾼다.
import { fileType } from "./resume.mjs";

export const proofLabels = { verified: "자료 확인", stated: "본인 진술", unverified: "미확인" };

export function cardInfo(work) {
  const commit = work.kind === "commit";
  const repo = commit && work.url?.match(/github\.com\/([^/]+\/[^/]+)/)?.[1];
  const links = [...new Map((work.links || []).map((l) => [l.posting_id + "\n" + l.requirement_id, l])).values()];
  return {
    summary: work.title,
    file: work.kind === "til" && !!fileType(work.title), // 커밋 제목은 README.md로 끝나도 파일이 아니다
    proof: proofLabels[work.proof] || proofLabels.unverified,
    place: [
      repo && ["저장소", repo],
      commit && ["커밋", work.version.slice(0, 7)],
      [commit ? "파일·줄" : "TIL 문단", work.location],
    ].filter(Boolean),
    url: work.url?.startsWith("https://") ? work.url : null,
    links,
  };
}

// S08: 같은 근거는 카드 한 장만 남긴다
export function uniqueWorks(list) {
  return [...new Map(list.map((w) => [w.evidence_id, w])).values()];
}
