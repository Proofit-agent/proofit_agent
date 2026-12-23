import { useEffect, useState } from "react";
import { ArrowRight, Bookmark, BriefcaseBusiness, ChevronRight, Sparkles } from "lucide-react";
import { alertInfo, coverageRows } from "../lib/alerts.mjs";
import { api, conversation } from "../lib/api.mjs";
import { deadlines, homeRows, staleAlert, weekOf } from "../lib/home.mjs";

function Schedule({ posts, select, disabled }) {
  const [now, setNow] = useState(null);
  const [picked, pick] = useState(null);
  useEffect(() => {
    setNow(new Date());
    const timer = setInterval(() => setNow(new Date()), 60000);
    return () => clearInterval(timer);
  }, []);
  if (!now) return null;
  const days = weekOf(now);
  const day = days.find(d => d.getTime() === picked) || now;
  const items = deadlines(posts, day);
  return <>
    <div className="week">{days.map((d,i) => {
      const count = deadlines(posts, d).length;
      return <button key={d.getTime()} aria-pressed={day.toDateString() === d.toDateString()}
        aria-label={d.toLocaleDateString("ko-KR") + " 마감 " + count + "건"}
        className={count ? "hasDeadline" : ""} onClick={() => pick(d.getTime())}>
        {"월화수목금토일"[i]}<b>{d.getDate()}</b></button>;
    })}</div>
    <div className="dayList" key={day.toDateString()}>{items.length ? items.map(p =>
      <button key={p.posting_id} disabled={disabled} onClick={() => select(p)}>
        <time>{new Date(p.deadline).toLocaleTimeString("ko-KR", {hour:"2-digit",minute:"2-digit",hour12:false})}</time>
        {p.company} · {p.position}</button>) : <small>{day.getMonth()+1}월 {day.getDate()}일에 마감되는 저장 공고가 없어요.</small>}</div>
  </>;
}

const views = { saved: "저장한 공고", news: "새 소식 있는 공고", calendar: "이번 주 마감", picks: "맞춤 추천" };

export function CareerHome({ posts, alerts, picks, open, select, inspect, disabled, preview, online, checking }) {
  const [view, setView] = useState("saved");
  const rows = homeRows(posts, alerts);
  const { post, alert } = rows[0] || {};
  // 대표 공고만 지금 판단을 읽어 알림과 비교한다. 모델은 부르지 않는다. data가 null이면 확인하지 못했다.
  // 연결 해제는 재평가 전에 판단을 먼저 되돌리므로 재평가가 시작할 때와 끝날 때 다시 읽는다
  const [current, setCurrent] = useState(null);
  const checked = alert && current?.id === alert.id ? current : null;
  useEffect(() => {
    if (!alert) return;
    let active = true;
    const done = data => active && setCurrent({ id: alert.id, data });
    api(conversation(alert.posting_id)).then(done, () => done(null));
    return () => { active = false; };
  }, [alert?.id, checking]);
  const info = alert && !(checked?.data && staleAlert(alert, checked.data)) ? alertInfo(alert) : null;
  const decision = !checked ? "다시 비교한 결과" : (checked.data ? "" : "알림 당시 · ") + (info?.decision || "다시 비교한 결과");
  const showLatest = () => select(info ? alert : post);
  const shown = rows.filter(r => view !== "news" || (r.alert && !r.alert.read_at));
  const suggestions = picks.filter(j => !posts.some(p => p.posting_id === j.posting_id));
  const steps = [
    ["공고 고르기", post ? `공고 ${posts.length}개를 저장했어요` : "관심 있는 채용 공고를 찾아 저장해요", () => open("jobs")],
    ["내 경험 추가", "GitHub·링크·파일로 작업물을 넣어요", () => open("library")],
    ["결과 보기", post ? "맞는 점과 부족한 점을 확인해요" : "공고를 고르면 볼 수 있어요", showLatest, !post],
  ];
  return <div className="careerHome">
    <div className="homeTitle">
      <h1>오늘은 어떤 <em>준비</em>를 해볼까요?</h1>
      <p>{preview ? "미리보기에서는 입력한 내용이 전송되거나 저장되지 않아요." :
        online === null ? "기록을 불러오는 중이에요." : online === false ? "세션 연결을 확인해 주세요." :
        "채용 공고와 내 경험을 비교해서, 지원할 만한지와 더 채울 점을 알려드려요."}</p>
    </div>
    <ol className="steps">{steps.map(([title, text, run, locked], i) => <li key={title}>
      <button disabled={disabled || locked} onClick={run}>
        <b>{i + 1}</b>
        <span><strong>{title}</strong><small>{text}</small></span>
      </button></li>)}</ol>
    {post && <section className="homeCard latest" aria-label="최근 결과">
      <div className="homeHero">
        <strong><Sparkles/>{info?.cause || "저장한 공고"}</strong>
        <h2>{info ? decision : "지원 준비를 이어가세요"}</h2>
      </div>
      <div className="featureBody">
        <div className="jobLine"><span className="jobIcon"><BriefcaseBusiness/></span>
          <div><small>{post.company}</small><h3>{post.position}</h3></div>
        </div>
        {info && <div className="snapshot" key={alert.id}>
          <small>알림 기준 · {alert.created_at && new Date(alert.created_at).toLocaleDateString("ko-KR")}</small>
          {coverageRows(alert.changes?.coverage).map(row => <div className="homeMeter" key={row.key}>
            <div>{row.label} 요건 충족률 <b>{row.text}</b></div>
            <div className="track"><span style={{width: row.value+"%"}}/></div>
          </div>)}
        </div>}
        <div className="homeActions">
          {info && <button disabled={disabled} onClick={() => inspect(alert)}>달라진 이유</button>}
          <button className="primary" disabled={disabled} onClick={showLatest}>결과 보기 <ArrowRight/></button>
        </div>
      </div>
    </section>}
    {(post || suggestions.length > 0) && <section className="homeCard">
      <div className="homeHead">
        <select aria-label="홈에서 볼 목록" value={view} onChange={e => setView(e.target.value)}>
          {Object.entries(views).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        {view !== "calendar" && <button disabled={disabled} onClick={() => open({ saved: "saved", news: "alerts", picks: "discover" }[view])}>
          전체 보기 <ChevronRight/></button>}
      </div>
      {view === "calendar" ? <Schedule posts={posts} select={select} disabled={disabled}/> :
        <div key={view} className="homeList">
          {view === "picks" ? suggestions.map(j => <button className="jobLine" key={j.posting_id} disabled={disabled} onClick={() => open("discover")}>
              <span className="jobIcon"><Bookmark/></span><span>{j.company} · {j.position}<small>이 탭에서 마지막으로 확인한 추천</small></span><ChevronRight/></button>) :
            shown.slice(0,3).map(({post:p,alert:a}) =>
              <button className="jobLine" key={p.posting_id} disabled={disabled} onClick={() => select(a || p)}>
                <span className="jobIcon">{p.company.slice(0,1)}</span>
                <span>{p.company} · {p.position}<small>{[a ? alertInfo(a).cause : "결과와 대화 열기",
                  p.deadline && new Date(p.deadline).toLocaleDateString("ko-KR") + " 마감"].filter(Boolean).join(" · ")}</small></span>
                {a && !a.read_at && <em>새 소식</em>}<ChevronRight/></button>)}
          {view === "picks" ? !suggestions.length && <p>전체 보기에서 희망 조건을 고르면 맞는 공고를 추천해 드려요.</p> :
            !shown.length && <p>{view === "news" ? "새 소식이 없어요." : "아직 저장한 공고가 없어요."}</p>}
        </div>}
    </section>}
  </div>;
}
