"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowRight, BriefcaseBusiness, ChevronDown, MessagesSquare, X } from "lucide-react";
import { api, conversation } from "../lib/api.mjs";
import "./interview.css";

// backend/app/agents/interview.py의 TOTAL과 같아야 한다.
const QUESTIONS = 7;

// start: 채팅에서 면접을 요청해 만든 버튼은 처음 그려질 때 바로 면접 창을 연다.
// onOpen: 사용자가 창을 열거나 닫으면 알린다. 채팅이 소식을 미룰지 정할 때 쓴다
export function DeepInterview({ posting, disabled, start = false, onOpen, info }) {
  const [open, setOpen] = useState(start);
  function toggle(value) {
    setOpen(value);
    onOpen?.(value);
  }
  const searches = useRef(new Map());
  return <>
    <button className="plain interviewEntry" disabled={disabled} onClick={() => toggle(true)}>
      <MessagesSquare size={17} /> {posting ? "AI 심층 면접" : "내 정보로 면접 연습"} <ArrowRight size={15} />
    </button>
    {open && <Session posting={posting} searches={searches.current} disabled={disabled} close={() => toggle(false)} info={info} />}
  </>;
}

function Session({ posting, searches, disabled, close, info }) {
  const dialog = useRef(null);
  const [resume, setResume] = useState(null); // 내 정보에 저장한 이력서. 확인 전에는 null, 없으면 빈 글
  const [website, setWebsite] = useState("");
  const [company, setCompany] = useState(null);
  const [history, setHistory] = useState([]);
  const [turn, setTurn] = useState(null);
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState(false);
  const endpoint = posting ? conversation(posting.posting_id) + "/interview" : "/interview/works";
  const [options, setOptions] = useState({});
  const board = options.domain;
  useEffect(() => {
    let active = true;
    api(endpoint + "/options").then(data => { if (active) setOptions(data); }).catch(() => {});
    api("/me/resume").then(data => { if (active) setResume(data.body); }).catch(() => {}); // 실패하면 시작할 때 다시 읽는다
    return () => { active = false; };
  }, [endpoint]);
  const report = turn?.report;
  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);
  useEffect(() => {
    dialog.current.scrollTop = 0;
  }, [turn, confirm]);

  function exit() {
    if (turn || busy) setConfirm(true);
    else close();
  }

  async function request(label, action) {
    if (busy) return;
    setBusy(label);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e.status ? e.message : "연결을 확인하고 다시 시도해 주세요.");
    } finally { setBusy(""); }
  }

  function lookup() {
    if (busy || disabled || company?.summary) return;
    request("기업의 공식 사이트를 확인하고 있어요.", async () => {
      const key = board || website.trim().toLowerCase().replace(/^https:\/\//, "").split(/[/?#]/)[0];
      const result = searches.get(key) || await api(endpoint + "/company", "POST", { version: posting.version, website });
      if (result.summary) searches.set(key, result);
      setCompany(result);
    });
  }

  function advance() {
    const next = turn ? [...history, { question: turn.question, answer: answer.trim() }] : [];
    request(next.length === QUESTIONS ? "답변 전체를 검토하고 있어요." : "다음 질문을 준비하고 있어요.", async () => {
      const mine = resume ?? (await api("/me/resume")).body;
      setResume(mine);
      const result = await api(endpoint, "POST", {
        ...(posting && { version: posting.version, company_notes: company?.summary || "" }),
        history: next, resume: mine,
      });
      setHistory(next);
      setTurn(result);
      setAnswer("");
    });
  }

  return <dialog ref={dialog} aria-label="AI 심층 면접" className="deepInterview"
    onCancel={e => { e.preventDefault(); exit(); }}>
    <div className="sheet">
      <div className="sheetTitle">
        <h2>AI 심층 면접</h2>
        <button className="icon" aria-label="면접 닫기" onClick={exit}><X /></button>
      </div>
      {confirm ? <>
        <h3>면접을 닫을까요?</h3>
        <p>답변과 피드백은 사라져요. 이미 보낸 분석 요청은 계속 처리될 수 있어요.</p>
        <div className="row"><button className="plain" onClick={() => setConfirm(false)}>돌아가기</button>
          <button className="primary" onClick={close}>닫기</button></div>
      </> : <>
        <div className="ivJob"><BriefcaseBusiness size={17} />{posting ? posting.company + " · " + posting.position : "내 정보 기반 면접"}</div>
        {!turn && <>
          <h3>{posting ? "지원 동기부터 문제 해결까지" : "프로젝트에서 맡은 역할과 문제 해결 과정"}</h3>
          <p>기본 질문 4개와 꼬리 질문 3개를 연습하고 종합 피드백을 받아요.</p>
          {posting && <section>
            <strong>기업 자료 찾기 · 선택</strong>
            <p>{board ? board + "에서 인재상과 최근 사업을 찾아요." : "공식 홈페이지 주소를 넣으면 해당 사이트 안에서 찾아요."}
              {" "}검색에는 도메인만 사용해요.</p>
            {!board && <input type="url" aria-label="기업 공식 홈페이지" placeholder="https://company.com"
              value={website} disabled={!!busy} maxLength={500}
              onChange={e => { setWebsite(e.target.value); setCompany(null); }} />}
            <button className="plain" disabled={disabled || !!busy || !!company?.summary || (!board && !website.trim())} onClick={lookup}>{company?.summary ? "검색 완료" : "기업 자료 검색"}</button>
            {company && <button className="plain" disabled={!!busy} onClick={() => setCompany(null)}>제외</button>}
          </section>}
        </>}
        {company?.summary ? <details open={!turn}>
          <summary>기업 자료 · {company.domain}<ChevronDown size={16} /></summary>
          <p>{company.summary}</p>
          {company.links.map((url, i) => <a key={url} href={url} target="_blank" rel="noreferrer">출처 {i + 1} ↗ </a>)}
        </details> : company && <p>출처가 확인된 자료가 없어 기업 검색 결과는 사용하지 않아요.</p>}
        {!turn ? <>
          <section>
            <strong>내 정보</strong>
            {resume === "" ? <p>저장된 이력서가 없어요. 내 정보에 {info.unsaved ? "적어 둔 이력서를 저장하면" : "등록하면"} 이력서 내용으로도 질문해요.</p>
              : <p>{resume === null ? "저장된 이력서를 확인하고 있어요." : "저장된 이력서를 읽고 질문을 준비해요."}
              {info.unsaved && " 아직 저장하지 않은 수정은 쓰지 않아요."}</p>}
            {(resume === "" || info.unsaved) &&
              <button className="plain" disabled={!!busy} onClick={() => { close(); info.open(); }}>내 정보 열기</button>}
            <small>{posting && "공고와 "}내 정보의 이력서·포트폴리오·작업물, 답변을 AI에 보내요. 면접 답변은 Proofit에 저장하지 않아요.</small>
          </section>
          <button className="primary" disabled={disabled || !!busy} onClick={advance}>면접 시작 <ArrowRight size={16} /></button>
        </> : report ? <>
          <h3>면접을 마쳤어요</h3>
          <blockquote>“{report.answer_quote}”</blockquote>
          {[["강점", report.strength], ["보완할 점", report.improvement], ["다음 연습", report.practice]].map(([title, content]) =>
            <section key={title}><strong>{title}</strong><p>{content}</p></section>)}
        </> : <>
          <div className="ivProgress"><progress max={QUESTIONS} value={history.length + 1} />{history.length + 1} / {QUESTIONS}</div>
          <small>{turn.topic} · {turn.follow_up ? "꼬리 질문" : "기본 질문"}</small>
          <h3 aria-live="polite">{turn.question}</h3>
          <blockquote><small>{turn.reference.label}</small>{turn.reference.quote}</blockquote>
          <details><summary>참고한 자료 <ChevronDown size={16} /></summary><p>{turn.materials.join(" · ")}</p></details>
          <textarea aria-label="면접 답변" value={answer} onChange={e => setAnswer(e.target.value)} disabled={!!busy}
            maxLength={2500} placeholder="답변을 적어 주세요." />
          <div className="ivActions"><small>{answer.length} / 2,500자</small>
            <button className="primary" disabled={disabled || !!busy || !answer.trim()} onClick={advance}>
              {history.length === QUESTIONS - 1 ? "종합 피드백 받기" : "답변하고 계속"}<ArrowRight size={16} />
            </button></div>
        </>}
        {busy && <p role="status">{busy}</p>}
        {error && <p role="alert">{error}</p>}
        {!!history.length && <details><summary>지난 문답 {history.length}개<ChevronDown size={16} /></summary>
          {history.map((pair, i) => <section key={i}><strong>{pair.question}</strong><p>{pair.answer}</p></section>)}
        </details>}
      </>}
    </div>
  </dialog>;
}
