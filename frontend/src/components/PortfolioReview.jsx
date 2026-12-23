"use client";

import { useEffect, useRef, useState } from "react";
import { FolderKanban } from "lucide-react";
import { api, conversation, gatewayTimeout } from "../lib/api.mjs";
import { basis, evidenceKinds, grouped, levels, ordered, safeUrl, shows, versionNote } from "../lib/portfolio.mjs";
import "./portfolio-review.css";

// 저장한 공고 상세의 포트폴리오 제안(#142). 보여 주기만 하고 저장하거나 승인을 바꾸지 않는다.
export function PortfolioReview({ posting, disabled }) {
  const [review, setReview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const live = useRef(false);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);

  async function load() {
    if (busy || disabled) return;
    setBusy(true);
    setError("");
    try {
      const result = await api(conversation(posting.posting_id) + "/portfolio-review", "POST");
      if (live.current) setReview(result);
    } catch (e) {
      if (live.current) setError(e.status && !gatewayTimeout(e) ? e.message
        : "포트폴리오 제안을 완료하지 못했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      if (live.current) setBusy(false);
    }
  }

  return (
    <>
      <button className="resumeEntry" disabled={disabled || busy} onClick={load}>
        <FolderKanban aria-hidden="true" /> {review ? "포트폴리오 순서 다시 추천받기" : "포트폴리오 순서 추천받기"}
      </button>
      <p className="portfolioStatus" role="status">{busy && "공고에 맞는 포트폴리오 순서를 정하고 있어요…"}</p>
      {error && <p className="portfolioStatus" role="alert">{error}</p>}
      {review && (
        <article className="resumeResult portfolioReview" aria-label="포트폴리오 제안" aria-busy={busy}>
          <header>
            <FolderKanban aria-hidden="true" />
            <h2>포트폴리오 제안</h2>
          </header>
          <p>{basis(review)}</p>
          {versionNote(posting, review) && <p><strong>{versionNote(posting, review)}</strong></p>}
          <Order order={review.order} />
          {grouped(review.suggestions).map((group) => (
            <section key={group.kind}>
              <h3>{group.label}</h3>
              {group.items.map((item) => <Suggestion key={item.suggestion_id} item={item} />)}
            </section>
          ))}
          {!review.suggestions.length && !ordered(review.order).front.length && <p>지금 자료로는 더 제안할 것이 없어요. 새 작업물을 추가한 뒤 다시 확인해 보세요.</p>}
          <small>제안은 저장되지 않아요. 원본 문서도 바꾸지 않으니 필요한 내용만 직접 반영해 주세요.</small>
        </article>
      )}
    </>
  );
}

function Order({ order }) {
  const { front, back, waiting } = ordered(order);
  if (!front.length && !waiting.length) return null;
  return (
    <section>
      <h3>추천 순서</h3>
      {front.length > 0 && <ol className="portfolioOrder">
        {front.map((work, i) => (
          <li className="portfolioItem" key={i}>
            <strong>{work.title}</strong>
            {shows(work).map((text) => <small key={text}>{text}</small>)}
          </li>
        ))}
      </ol>}
      {front.length > 0 && back.length > 0 && <p>이 공고와 맞는 요건을 찾지 못해 뒤로 두면 좋아요 · {back.map((w) => w.title).join(", ")}</p>}
      {waiting.length > 0 && <p>아직 이 공고와 비교하지 않은 작업물이에요 · {waiting.map((w) => w.title).join(", ")}</p>}
    </section>
  );
}

function Suggestion({ item }) {
  return (
    <div className="portfolioItem">
      <p>{item.text}</p>
      {item.document_location && <small>내 포트폴리오 · {item.document_location}</small>}
      {item.requirements.map((r) => (
        <small key={r.requirement_id}>공고 요건({levels[r.level]}) · {r.text}</small>
      ))}
      {item.evidence.length > 0 && (
        <details>
          <summary>내 근거 {item.evidence.length}개</summary>
          {item.evidence.map((e) => (
            <div key={e.evidence_id}>
              <strong>{evidenceKinds[e.kind]} · {e.title}</strong>
              {safeUrl(e.url) && <a href={e.url} rel="noopener noreferrer" target="_blank">원문 보기 ↗</a>}
              <blockquote>{e.excerpt}</blockquote>
            </div>
          ))}
        </details>
      )}
    </div>
  );
}
