const backend = process.env.PROOFIT_API_ORIGIN || "http://127.0.0.1:8000";
const url = new URL(backend);
if (
  !["https:", "http:"].includes(url.protocol) ||
  url.username ||
  url.password ||
  url.pathname !== "/" ||
  url.search ||
  url.hash
) {
  throw Error("PROOFIT_API_ORIGIN에는 FastAPI 서버의 주소만 입력하세요.");
}
if (process.env.VERCEL && url.protocol !== "https:") {
  throw Error("Vercel 환경에 HTTPS PROOFIT_API_ORIGIN을 설정하세요.");
}

export default {
  devIndicators: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: url.origin + "/api/:path*" }];
  },
};
