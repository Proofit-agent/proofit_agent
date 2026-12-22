import { useEffect, useState } from "react";
import { ArrowRight, Bookmark, BriefcaseBusiness, ChevronRight, ChevronDown, Plus, Sparkles } from "lucide-react";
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
  return <section className="homeCard calendar">
    <div className="homeHead"><h2>공고 마감 일정</h2><small>{day.getMonth()+1}월 {day.getDate()}일</small></div>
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
        {p.company} · {p.position}</button>) : <small>이날 마감되는 저장 공고가 없어요.</small>}</div>
  </section>;
}

export function CareerHome({ posts, alerts, picks, open, select, inspect, disabled, account, preview, online, checking }) {
  const [section, setSection] = useState(null);
  const [tab, setTab] = useState(0);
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
  const decision = !checked ? "재평가 결과" : (checked.data ? "" : "알림 당시 · ") + (info?.decision || "재평가 결과");
  const sections = ["저장 공고", "마감 일정", "맞춤 추천"];
  const tabs = ["전체", "새 소식", "마감일 있음"];
  const shown = rows.filter(r => !tab || (tab === 1 ? r.alert && !r.alert.read_at : r.post.deadline));
  const suggestions = picks.filter(j => !posts.some(p => p.posting_id === j.posting_id));
  return <div className="careerHome">
    <div className="homeTitle">
      <div><h1>{account?.label ? "내 커리어 홈" : "커리어 홈"}</h1>
        <p>{preview ? "미리보기에서는 입력한 내용이 전송되거나 저장되지 않아요." :
          online === null ? "기록을 불러오는 중이에요." : !online ? "세션 연결을 확인해 주세요." : null}</p></div>
      <button className="primary" disabled={disabled} onClick={() => open("library")}><Plus/> 경험 추가</button>
    </div>
    <section className="homeCard">
      <div className="sunrise">
        <strong><Sparkles/>{info?.cause || (post ? "저장한 공고" : "첫 지원 준비")}</strong>
        <h2>{info ? decision : post ? "지원 준비를 이어가세요" : "관심 공고부터 살펴볼까요?"}</h2>
      </div>
      <div className="featureBody">
        {post ? <>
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
            {info && <button className="reasonLink" disabled={disabled} onClick={() => inspect(alert)}>근거 보기</button>}
            <button className="primary" disabled={disabled} onClick={() => select(info ? alert : post)}>최신 결과 보기 <ArrowRight/></button>
          </div>
        </> : <>
          <p>공고를 저장하면 새 경험을 추가할 때 다시 검토해요.</p>
          <div className="homeActions">
            <button disabled={disabled} onClick={() => open("job")}>직접 입력</button>
            <button className="primary" disabled={disabled} onClick={() => open("jobs")}>공고 찾기 <ArrowRight/></button>
          </div>
        </>}
      </div>
    </section>
    <div className="homeShortcuts">
      {sections.map(label => <button key={label} aria-expanded={section === label}
        onClick={() => setSection(section === label ? null : label)}>
        {label}<ChevronDown/>
      </button>)}
    </div>
    {section === "저장 공고" && <section className="homeCard">
      <div className="homeHead"><h2>저장한 공고</h2><button disabled={disabled} onClick={() => open("saved")}>전체 보기 <ChevronRight/></button></div>
      <div className="homeTabs">{tabs.map((t,i) => <button key={t} aria-pressed={tab===i} onClick={() => setTab(i)}>{t}</button>)}</div>
      <div key={tab} className="homeList">{shown.slice(0,3).map(({post:p,alert:a}) =>
        <button className="jobLine" key={p.posting_id} disabled={disabled} onClick={() => select(a || p)}>
          <span className="jobIcon">{p.company.slice(0,1)}</span>
          <span>{p.company} · {p.position}<small>{tab===2 ? new Date(p.deadline).toLocaleString("ko-KR") : a ? alertInfo(a).cause : "공고 대화 열기"}</small></span>
          {a && !a.read_at && <em>새 소식</em>}<ChevronRight/></button>)}
        {!shown.length && <p>{tab ? "조건에 맞는 공고가 없어요." : "저장한 공고와 재평가 소식이 여기에 표시돼요."}</p>}
      </div>
    </section>}
    {section === "마감 일정" && <Schedule posts={posts} select={select} disabled={disabled}/>}
    {section === "맞춤 추천" && <section className="homeCard">
      <div className="homeHead"><h2>맞춤 공고</h2><button disabled={disabled} onClick={() => open("discover")}>추천 확인 <ChevronRight/></button></div>
      {suggestions.length ? <><small className="lastSeen">이 탭에서 마지막으로 확인한 추천</small>
        {suggestions.map(j => <button className="jobLine" key={j.posting_id} disabled={disabled} onClick={() => open("discover")}>
          <span className="jobIcon"><Bookmark/></span><span>{j.company}<small>{j.position}</small></span><ChevronRight/></button>)}</> :
        <p>희망 직무와 포트폴리오를 바탕으로 내 경험과 연결되는 공고를 찾아보세요.</p>}
      <button className="homeBrowse" disabled={disabled} onClick={() => open("jobs")}>전체 공고 둘러보기 <ArrowRight/></button>
    </section>}
  </div>;
}
