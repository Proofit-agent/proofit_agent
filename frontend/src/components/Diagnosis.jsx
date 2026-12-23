import { Sparkles } from "lucide-react";
import { ResumeReviewResult } from "./ResumeReview";
import { PortfolioReview } from "./PortfolioReview";

// 이력서와 포트폴리오를 한 번에 본 진단 결과
export function Diagnosis({ value, anchor, disabled, openInfo, retry }) {
  const { posting, resume, portfolio } = value;
  const parts = [["resume", "이력서", resume, "문장별 수정안"], ["portfolio", "포트폴리오", portfolio, "작업물 순서와 보완할 점"]];
  return (
    <article className="resumeResult" ref={anchor} aria-label="진단 결과">
      <header>
        <Sparkles aria-hidden="true" />
        <h2>진단 결과</h2>
      </header>
      <p>내 정보를 {posting.company} · {posting.position} 공고와 맞춰 봤어요.</p>
      {parts.map(([key, name, part, gives]) => (
        <section className="diagnosisPart" key={key} aria-label={name + " 진단"}>
          <h2>{name}</h2>
          {!part ? <>
            <p>아직 등록하지 않았어요. 내 정보에 등록하면 {gives}도 볼 수 있어요.</p>
            <button className="plain" disabled={disabled} onClick={openInfo}>내 정보 열기</button>
          </> : part.error ? <p role="alert">{part.error}</p>
            : key === "resume" ? <ResumeReviewResult review={part.data} />
              : <PortfolioReview posting={posting} review={part.data} />}
          {(part?.error || part?.data?.suggestions_failed) &&
            <button className="plain" disabled={disabled} onClick={() => retry(key)}>{name} 다시 진단하기</button>}
        </section>
      ))}
    </article>
  );
}
