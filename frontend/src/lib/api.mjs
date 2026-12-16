export const user = "/users/guest";
export const works = user + "/works";
export const conversation = (id) => "/conversations/guest/" + encodeURIComponent(id);
export const statuses = {
  approved: "모의 지원함에 저장했습니다.",
  rejected: "제안을 거절했습니다.",
  cancelled: "취소된 제안입니다.",
  invalidated: "공고가 변경되어 이전 제안은 만료됐습니다.",
};

export async function api(path, method = "GET", body) {
  const res = await fetch("/api" + path, {
    method,
    cache: "no-store",
    ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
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

function postingId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  // 로컬 네트워크의 HTTP 시연에서는 randomUUID가 제공되지 않을 수 있다.
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) =>
    n.toString(16).padStart(2, "0"),
  ).join("");
}

export async function submitPosting(pending, { company, position, raw_text }) {
  const previous = pending.current;
  if (!previous || previous.company !== company || previous.position !== position || previous.raw_text !== raw_text) {
    pending.current = { id: postingId(), company, position, raw_text };
  }
  // 서버에 이미 반영됐을 수 있으므로 대화까지 읽은 뒤에만 재시도 ID를 해제한다.
  const attempt = pending.current;
  await api(user + "/postings/" + attempt.id, "PUT", { company, position, raw_text, expected_version: 0 });
  const data = await api(conversation(attempt.id));
  if (data?.posting?.posting_id !== attempt.id) throw Error("공고를 다시 확인해 주세요.");
  if (pending.current === attempt) pending.current = null;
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
