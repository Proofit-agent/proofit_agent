import "pretendard/dist/web/variable/pretendardvariable.css";
import "./globals.css";
import "./home.css";

export const metadata = {
  title: "Proofit · 나의 취업 준비",
  description: "채용 공고와 내 경험을 비교하고, 새로운 작업으로 바뀐 지원 준비 상태를 확인하세요.",
};
export default function Layout({ children }) {
  return (
    <html lang="ko">
      <body>{children}</body>
    </html>
  );
}
