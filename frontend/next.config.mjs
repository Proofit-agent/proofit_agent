// Services에서는 루트 vercel.json이 /api를 같은 배포의 FastAPI로 전달한다.
const integrated = process.env.PROOFIT_INTEGRATED === "1";
const backend = integrated ? null : process.env.PROOFIT_API_ORIGIN?.trim() ||
  (process.env.VERCEL ? null : "http://127.0.0.1:8000");
const url = backend ? new URL(backend) : null;
if (
  url &&
  (!["https:", "http:"].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.pathname !== "/" ||
    url.search ||
    url.hash)
) {
  throw Error("PROOFIT_API_ORIGIN에는 FastAPI 서버의 주소만 입력하세요.");
}
if (url && process.env.VERCEL && url.protocol !== "https:") {
  throw Error("Vercel 환경에 HTTPS PROOFIT_API_ORIGIN을 설정하세요.");
}

export default {
  devIndicators: false,
  env: { PROOFIT_PREVIEW_ONLY: integrated || url ? "0" : "1" },
  async rewrites() {
    if (!url) return [];
    return [{ source: "/api/:path*", destination: url.origin + "/api/:path*" }];
  },
};
