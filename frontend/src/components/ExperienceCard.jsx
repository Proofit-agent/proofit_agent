import { useState } from "react";
import { cardInfo } from "../lib/experience.mjs";
import { FileCard } from "./FileCard";

// 경험 카드(#87). 수행 업무 요약, 근거 위치, 증빙 상태, 연결된 공고·요건을 보여준다.
export default function ExperienceCard({ work, busy, disconnect }) {
  const [asking, setAsking] = useState(false);
  const card = cardInfo(work);
  return (
    <article className="experience">
      <div className="resultHead">
        {card.file ? <FileCard name={card.summary} detail={"글 " + work.excerpt.length.toLocaleString() + "자"} /> : <strong>{card.summary}</strong>}
        <span className={work.proof === "verified" ? "ACTION" : "HOLD"}>{card.proof}</span>
      </div>
      {!card.file && <dl>
        {card.place.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>}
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
        <summary>{card.file ? "읽은 내용 확인" : "원문"}</summary>
        <p className="original">{work.excerpt}</p>
      </details>
      {asking ? (
        <div role="group" aria-label="연결 해제 확인">
          <p className="hint">
            이 작업물을 쓴 결과와 승인 대기를 거두고 공고를 다시 검토해요. 이미 승인한 문장은 서버 기록에 남아요.
            {work.kind === "commit" && " 다시 연결하려면 이 커밋의 링크를 직접 추가하세요."}
          </p>
          <div className="row">
            <button type="button" className="plain" disabled={busy} onClick={() => disconnect(work)}>
              연결 해제하기
            </button>
            <button type="button" className="plain" disabled={busy} onClick={() => setAsking(false)}>
              취소
            </button>
          </div>
        </div>
      ) : (
        <button type="button" className="plain" disabled={busy} onClick={() => setAsking(true)}>
          연결 해제
        </button>
      )}
    </article>
  );
}
