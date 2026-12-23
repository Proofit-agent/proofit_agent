import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api.mjs";
import { statusLabels } from "../lib/alerts.mjs";
import "./roadmap.css";

const path = "/me/roadmap";

export function Roadmap({ checking, posts, disabled, onSource, onAdd, onJobs }) {
  const [data, setData] = useState(null);
  const [plans, setPlans] = useState({});
  const [request, setRequest] = useState("");
  const [error, setError] = useState("");
  const [revision, refresh] = useState(0);
  const [notice, setNotice] = useState("");
  const anchor = useRef(null);
  useEffect(() => {
    if (checking) return;
    let live = true;
    setData(null);
    setError("");
    api(path).then(result => {
      if (live) setData(result);
    }).catch(() => {
      if (live) setError("저장한 공고를 불러오지 못했어요. 다시 확인해 주세요.");
    });
    return () => { live = false; };
  }, [checking, revision, posts]);
  useEffect(() => {
    if (data && !revision && !anchor.current?.dataset.shown) {
      if (anchor.current) anchor.current.dataset.shown = "true";
      anchor.current?.scrollIntoView({ block: "nearest" });
    }
  }, [data, revision]);
  async function practice(id) {
    setNotice("");
    setRequest(id);
    setError("");
    try {
      const plan = await api(path + "/" + id, "POST");
      setPlans(previous => ({ ...previous, [id]: plan }));
    } catch (e) {
      if (e.status === 409) {
        setNotice(e.message);
        refresh(n => n + 1);
      }
      else if (e.status === 429) setError(e.message);
      else setError("계획을 만들지 못했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      setRequest("");
    }
  }
  const locked = disabled || checking || !!request;
  return (
    <section className="growthPlan" aria-label="성장 로드맵">
      <header ref={anchor}>
        <strong>성장 로드맵</strong>
        <button className="plain" disabled={locked} onClick={() => refresh(n => n + 1)}>새로 확인</button>
      </header>
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
      {checking ? <p>새 작업물로 요건을 다시 확인하고 있어요.</p> : !data ?
        !error && <p role="status">공고별 근거를 모으고 있어요.</p> :
        !data.active ? <button className="plain" disabled={locked} onClick={onJobs}>먼저 공고를 찾아 저장하세요</button> : <>
          <p>마감일이 지나지 않은 공고 {data.active}건 중 필수 요건으로 자주 나온 주제부터 보여드려요.
            근거가 더 필요하다는 뜻이며 실제 역량과는 다를 수 있어요.</p>
          {!!data.pending && <p>판단 중인 공고 {data.pending}건은 제외했어요.</p>}
          {!!data.incomplete && <p>요건이나 판정을 확인하지 못한 공고가 {data.incomplete}건 있어요. 원문과 분석 결과를 확인해 주세요.</p>}
          {!data.incomplete && !data.pending && !data.topics.length && <p>현재 판정된 요건에 추가로 확인할 근거가 없어요.</p>}
          {data.topics.map((topic, index) => {
            const plan = plans[topic.id];
            return <article key={topic.id}>
              <small>관련 공고 {topic.count}건 · 필수 {topic.required}건</small>
              <h3>{index + 1}. {topic.title}</h3>
              {topic.sources.some(s => !s.auto_refresh) && <p>작업물을 추가하면 보완이 필요한 공고만 자동으로 갱신돼요. 다른 공고는 마지막 판정 기준이에요.</p>}
              <details>
                <summary>공고 요건과 내 근거 보기</summary>
                {topic.sources.map(s => <div key={JSON.stringify([s.posting_id, s.requirement_id])}>
                  <button className="plain" disabled={locked} onClick={() => onSource(s)}>
                    {s.company} · {s.position} ↗
                  </button>
                  <p>{s.text} · {s.level === "required" ? "필수" : "우대"} · {statusLabels[s.status]}{!s.auto_refresh && " · 자동 갱신 제외"}</p>
                </div>)}
              </details>
              {plan && <div aria-live="polite">
                <strong>{plan.project}</strong>
                <ol>{plan.steps.map((step, i) => <li key={i}>{step}</li>)}</ol>
                <p>{plan.evidence}</p>
                {!topic.credential && <button className="plain" disabled={locked} onClick={onAdd}>작업물 추가</button>}
              </div>}
              {(!plan || plan.kind === "fallback") &&
                <button className="primary" disabled={locked} onClick={() => practice(topic.id)}>
                  {request === topic.id ? "준비 중…" : topic.credential ? "조건 확인 방법" : plan ? "실습 다시 제안받기" : "실습 계획 만들기"}
                </button>}
            </article>;
          })}
        </>}
    </section>
  );
}
