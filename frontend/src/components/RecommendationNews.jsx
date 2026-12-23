import { useEffect, useRef, useState } from "react";
import { newsTitle, visibleNews } from "../lib/recommendation-news.mjs";
import { api, user } from "../lib/api.mjs";
import "./recommendation-news.css";

const path = user + "/recommendations/news";

// 공고 대화를 만들거나 모델에 전송하지 않고, 확인 전까지 채팅 입력창 위에 둔다.
export function RecommendationNews({ Dialog, save, forget, posts, setPosts }) {
  const pending = useRef([]);
  const [items, setItems] = useState([]);
  const [open, setOpen] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (sending) return;
    let active = true, loading = false;
    async function refresh() {
      if (document.hidden || loading || document.querySelector(".deepInterview[open]")) return;
      loading = true;
      try {
        const next = await api(path);
        // 첫 분석을 정기 수집이 대신 마치면 저장 목록으로 옮겨 보여 준다.
        const ids = next.filter(job => job.pending).map(job => job.posting_id);
        const updated = pending.current.some(id => !ids.includes(id)) ? await api(user + "/postings") : null;
        if (active && !document.querySelector(".deepInterview[open]")) {
          if (updated) setPosts(updated);
          pending.current = ids;
          setItems(next);
          if (!next.length) setOpen(false);
        }
      } catch {
        if (active) {
          setItems([]);
          setOpen(false);
        }
      } finally {
        loading = false;
      }
    }
    refresh();
    const timer = setInterval(refresh, 30000);
    document.addEventListener("visibilitychange", refresh);
    document.addEventListener("close", refresh, true);
    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
      document.removeEventListener("close", refresh, true);
    };
  }, [sending, setPosts]);

  const jobs = visibleNews(items, posts);
  if (!jobs.length) return null;

  async function feedback(job, action) {
    setSending(true);
    setError("");
    try {
      await api(path + "/" + encodeURIComponent(job.posting_id), "PUT", { fingerprint: job.fingerprint, action });
      if (action === "dismiss") forget(job.posting_id);
      setItems(old => old.filter(j => j.fingerprint !== job.fingerprint));
      if (jobs.length === 1) setOpen(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setSending(false);
    }
  }

  return <>
    <div role="status" className="recommendationNews">
      <button onClick={() => { setError(""); setOpen(true); }}>
        <strong>{newsTitle(jobs)}</strong>
        <span>{jobs[0].company} · {jobs[0].position}{jobs.length > 1 && " 외"}</span>
        <b>보기 ›</b>
      </button>
    </div>
    {open && <Dialog title={jobs.some(job => job.pending) ? "공고 분석과 추천" : "새 맞춤 공고"} close={() => setOpen(false)}>
      <section className="discovery">
        {error && <p role="alert">{error}</p>}
        {jobs.map(job => <article key={job.posting_id}>
          <small>{job.company}</small>
          <h3>{job.position}</h3>
          {job.pending && <p>저장된 공고예요. 다음 수집 때 다시 분석하거나 지금 재시도할 수 있어요.</p>}
          {job.requirements.length > 0 && <dl><dt>내 경험과 연결된 공고 요건</dt>
            {job.requirements.map((text, i) => <dd key={i}>{text}</dd>)}</dl>}
          {job.deadline && <small>{new Date(job.deadline).toLocaleString("ko-KR")} 마감</small>}
          <div className="discoveryActions">
            {job.source_url.startsWith("https://") &&
              <a href={job.source_url} target="_blank" rel="noreferrer">공고 원문 ↗</a>}
            <button disabled={sending} className="primary" onClick={() => save(job)}>
              {job.pending ? "분석 다시 시도" : "저장하고 분석하기"}
            </button>
            {!job.pending && <>
              <button disabled={sending} className="plain" onClick={() => feedback(job, "read")}>확인</button>
              <button disabled={sending} className="plain" onClick={() => feedback(job, "dismiss")}>관심 없음</button>
            </>}
          </div>
        </article>)}
      </section>
    </Dialog>}
  </>;
}
