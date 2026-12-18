import { cardInfo } from "../lib/experience.mjs";

// 경험 카드(#87). 수행 업무 요약, 근거 위치, 증빙 상태, 연결된 공고·요건을 보여준다.
export default function ExperienceCard({ work }) {
  const card = cardInfo(work);
  return (
    <article className="experience">
      <div className="resultHead">
        <strong>{card.summary}</strong>
        <span className={work.proof === "verified" ? "ACTION" : "HOLD"}>{card.proof}</span>
      </div>
      <dl>
        {card.place.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {card.url && (
        <a href={card.url} rel="noopener noreferrer" target="_blank">
          원문 보기 ↗
        </a>
      )}
      <p className="hint">
        {card.links.length
          ? "연결된 요건 · " + card.links.map((l) => `${l.company || l.posting_id} ${l.requirement || l.requirement_id}`).join(" / ")
          : "아직 연결된 공고 요건이 없어요."}
      </p>
      <details>
        <summary>원문</summary>
        <p className="original">{work.excerpt}</p>
      </details>
    </article>
  );
}
