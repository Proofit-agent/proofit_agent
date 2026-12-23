import { conversation, gatewayTimeout, works } from "./api.mjs";

const part = (result, name) => result.status === "fulfilled" ? result.value && { data: result.value }
  : { error: result.reason.status && !gatewayTimeout(result.reason) ? result.reason.message
    : name + " 진단을 끝내지 못했어요. 잠시 후 다시 시도해 주세요." };

// 내 정보에 등록한 이력서와 포트폴리오를 한 번에 공고와 맞춰 본다. 등록하지 않은 쪽은 null이다.
// 한쪽이 실패해도 끝난 쪽은 보여 준다. only를 주면 그쪽만 다시 진단해 돌려준다
export async function diagnose(api, posting, only) {
  const wants = (name) => !only || only === name;
  const [resume, list, document] = await Promise.all([
    wants("resume") ? api("/me/resume") : { body: "" },
    wants("portfolio") ? api(works) : [],
    wants("portfolio") ? api(works + "/portfolio") : null,
  ]);
  const path = conversation(posting.posting_id);
  const [first, second] = await Promise.allSettled([
    resume.body.trim() ? api(path + "/resume-review", "POST", { resume: resume.body }) : null,
    list.length || document ? api(path + "/portfolio-review", "POST") : null,
  ]);
  const expired = [first, second].find(r => r.reason?.status === 401);
  if (expired) throw expired.reason;
  return {
    posting,
    ...(wants("resume") && { resume: part(first, "이력서") }),
    ...(wants("portfolio") && { portfolio: part(second, "포트폴리오") }),
  };
}
