export const user = "/users/guest";
export const works = user + "/works";
export const conversation = (id) => "/conversations/guest/" + encodeURIComponent(id);
export const statuses = {
  approved: "승인한 문장을 저장했어요. 기업에는 보내지 않았어요.",
  rejected: "제안을 거절했습니다.",
  cancelled: "취소된 제안입니다.",
  invalidated: "공고나 작업물이 바뀌어 이전 제안은 만료됐습니다.",
};

// 탭이 처음 본 계정과 쿠키가 달라지면 서버가 요청을 거절한다. 인증은 HttpOnly 쿠키로만 한다.
let context;
export async function openSession() {
  const account = await api("/auth/me");
  context = account.context;
  await api("/session", "POST");
  return account;
}

export async function api(path, method = "GET", body) {
  const res = await fetch("/api" + path, {
    method,
    cache: "no-store",
    headers: {
      ...(context ? { "X-Proofit-Context": context } : {}),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const message =
      typeof data?.detail === "string"
        ? data.detail
        : "요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.";
    throw Object.assign(new Error(message), { status: res.status });
  }
  if (res.headers.get("content-type")?.includes("application/json") !== true)
    throw Error("API 연결을 확인해 주세요.");
  return data;
}

// 함수 시간 한도나 게이트웨이 오류로 응답을 받지 못했다. 요청이 실패했다는 뜻은 아니다
export const gatewayTimeout = (error) => [502, 503, 504].includes(error?.status);

function postingId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  // 로컬 네트워크의 HTTP 시연에서는 randomUUID가 제공되지 않을 수 있다.
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) =>
    n.toString(16).padStart(2, "0"),
  ).join("");
}

export async function submitPosting(pending, { company, position, raw_text }) {
  const matches = (p) => p.company === company && p.position === position && p.raw_text === raw_text;
  // 새 대화·새로고침 후에도 현재 세션에서 완료된 분석은 다시 실행하지 않는다.
  const saved = (await api(user + "/postings")).find(matches);
  let attempt = pending.current;
  if (!saved) {
    if (!attempt || !matches(attempt)) {
      attempt = { id: postingId(), company, position, raw_text };
      pending.current = attempt;
    }
    await api(user + "/postings/" + attempt.id, "PUT", { company, position, raw_text, expected_version: 0 });
  }
  const id = saved ? saved.posting_id : attempt.id;
  const data = await api(conversation(id));
  if (data?.posting?.posting_id !== id) throw Error("공고를 다시 확인해 주세요.");
  if (attempt && pending.current === attempt && matches(attempt)) pending.current = null;
  return data;
}

export function reviewable({ posting, pack, approval, response }) {
  return Boolean(
    pack?.sentence &&
    approval?.status === "pending" &&
    approval.pack_id === pack.pack_id &&
    approval.posting_version === pack.posting_version &&
    (posting?.version === pack.posting_version ||
      (response?.decision === "SILENT" && posting?.version > pack.posting_version)),
  );
}

export function approvalBody(approval, approve) {
  return { approval_id: approval.approval_id, document_hash: approval.document_hash, approve };
}
