import { Recommendations } from "./Career";
import { useEffect, useState } from "react";
import { api, user } from "../lib/api.mjs";
import { choiceName, fields, groupsFor, MAX_TERMS, preferences, proof } from "../lib/preferences.mjs";
import { Dropdown } from "./Dropdown";
import "./discovery.css";

const path = user + "/preferences";

function Candidate({ job, save, busy }) {
  return (
    <article>
      <small>{[job.company, job.location, job.seniority, job.employment].filter(Boolean).join(" · ")}</small>
      <h3>{job.position}</h3>
      <dl>
        <dt>내 포트폴리오에서 찾은 방향</dt>
        <dd>{job.portfolio_line}</dd>
        <dt>연결된 공고 요건</dt>
        <dd>{job.requirement}</dd>
        <dt>이 요건의 근거</dt>
        <dd>{proof[job.interest_status]}
          {job.evidence_titles?.map((title, i) => <small key={i}>{title}</small>)}
        </dd>
      </dl>
      <small>{new Date(job.checked_at).toLocaleString("ko-KR")} 분석
        {job.deadline && " · " + new Date(job.deadline).toLocaleString("ko-KR") + " 마감"}
      </small>
      <div className="discoveryActions">
        {job.source_url.startsWith("https://") &&
          <a href={job.source_url} target="_blank" rel="noreferrer">공고 원문 ↗</a>}
        <button disabled={busy} className="primary" onClick={() => save(job)}>저장하고 분석하기</button>
      </div>
    </article>
  );
}

// 조건을 고르는 양식. 고른 값은 숨긴 칸에 담아 예전 양식과 같은 형식으로 보낸다
function Conditions({ prefs, disabled, onSubmit, children }) {
  const [picked, pick] = useState(() => Object.fromEntries(fields.map(([key]) => [key, prefs?.[key] || []])));
  const [own, setOwn] = useState("");
  const [added, keep] = useState([]);
  // 서버가 소문자로 저장하므로 같은 값이 두 번 들어가지 않게 맞춘다
  const typed = own.split(/[,，]/).map(v => v.trim().replace(/\s+/g, " ").toLowerCase()).filter(Boolean);
  const positions = [...new Set([...picked.positions, ...typed])];
  const over = positions.length > MAX_TERMS;
  const full = picked.positions.length >= MAX_TERMS;
  function add() {
    if (over || !typed.length) return;
    pick(old => ({ ...old, positions }));
    keep(old => [...old, ...typed]);
    setOwn("");
  }
  // 저장했던 값과 직접 적은 값은 체크를 풀어도 목록에 남긴다
  const listed = key => [...new Set([...(prefs?.[key] || []), ...(key === "positions" ? added : [])])];
  return (
    <form onSubmit={onSubmit}>
      <strong>어떤 일을 하고 싶으세요?</strong>
      <p>직무만 골라도 돼요. 여러 개를 고르면 하나만 맞아도 찾아요.</p>
      <div className="dropdownRow">
        {fields.map(([key, label]) => (
          <Dropdown key={key} name="conditions" label={label + (key === "positions" ? " (필수)" : "")} disabled={disabled}
            max={MAX_TERMS - (key === "positions" ? positions.length - picked.positions.length : 0)}
            empty={key === "positions" ? "직무를 골라 주세요" : "상관없음"}
            groups={groupsFor(key, listed(key))} values={picked[key]} change={next => pick(old => ({ ...old, [key]: next }))}>
            {key === "positions" && <div className="ownChoice">
              <input value={own} aria-label="목록에 없는 직무" placeholder="목록에 없으면 직접 적기" maxLength={60} disabled={disabled || full}
                onChange={e => setOwn(e.target.value)}
                onKeyDown={e => { if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); add(); } }} />
              <button type="button" className="plain" disabled={disabled || over || !typed.length} onClick={add}>추가</button>
              {over && <small role="alert">직무는 {MAX_TERMS}개까지 고를 수 있어요.</small>}
            </div>}
          </Dropdown>
        ))}
      </div>
      {fields.map(([key]) => <input key={key} type="hidden" name={key}
        value={(key === "positions" ? positions : picked[key]).join(",")} />)}
      <small>새 공고는 국내 개발 직군만 모으고 있어요. 지역·경력·고용 형태는 그 조건이 적힌 공고만 나오니,
        결과가 적으면 비워 두세요. 포트폴리오까지 등록하면 새 공고가 들어올 때 자동으로 추천해요.</small>
      <button className="primary" disabled={disabled || over || !positions.length}>조건 저장하고 추천받기</button>
      {children}
    </form>
  );
}

export function Discovery({ onResults, portfolio, save, browse, busy }) {
  const [data, setData] = useState(null);
  const [edit, setEdit] = useState(false);
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState("추천 설정을 확인하고 있어요.");

  async function refresh(method = "GET", body, active = () => true) {
    setMessage("");
    try {
      setLoading("추천 설정을 확인하고 있어요.");
      const state = await api(path, method, body);
      if (!active()) return;
      onResults([]);
      setData(state);
      setEdit(!state.preferences);
      if (state.preferences && state.portfolio) {
        setLoading("희망 조건을 확인하고 포트폴리오를 공고 요건과 대조하고 있어요.");
        const results = await api(user + "/recommendations", "POST");
        if (active()) {
          onResults(results.items || []);
          setData(results);
          setEdit(!results.preferences);
        }
      }
    } catch (e) {
      if (active()) setMessage(e.status ? e.message : "연결을 확인하고 다시 시도해 주세요.");
    } finally {
      if (active()) setLoading("");
    }
  }
  useEffect(() => {
    let active = true;
    refresh("GET", undefined, () => active);
    return () => { active = false; };
  }, []);

  function submit(event) {
    event.preventDefault();
    try {
      refresh("PUT", preferences(new FormData(event.currentTarget)));
    } catch (error) {
      setMessage(error.message);
    }
  }
  const prefs = data?.preferences;
  const disabled = !!loading || busy;
  return (
    <section className="discovery">
      {edit ? (
        <Conditions key={prefs ? "saved" : "new"} prefs={prefs} disabled={disabled} onSubmit={submit}>
          {prefs && <button type="button" disabled={disabled} onClick={() => refresh("DELETE")}>
            조건 삭제하고 자동 추천 끄기
          </button>}
        </Conditions>
      ) : prefs && (
        <>
          <div className="discoveryActions">
            <strong>{fields.flatMap(([key]) => prefs[key].map(v => choiceName(key, v))).join(" · ")}</strong>
            <button disabled={disabled} onClick={() => { setEdit(true); setMessage(""); }}>조건 수정</button>
          </div>
          {!data.portfolio ? (
            <>
              <p>이제 링크나 파일로 포트폴리오를 등록해 주세요. 내 포트폴리오와 이어지는 공고를 찾아 드려요.</p>
              <button className="primary" disabled={disabled} onClick={portfolio}>포트폴리오 등록하기</button>
            </>
          ) : (
            <>
              {data.incomplete && <p>일부 기업의 공고를 불러오지 못했어요.</p>}
              {data.busy && <p>추천을 분석하고 있어요. 잠시 후 다시 확인해 주세요.</p>}
              {data.items?.length === 0 && !data.busy && !data.incomplete &&
                <p>이번에 확인한 공고 중 조건과 관심 업무에 맞는 새 공고가 없어요. 조건을 넓히거나 포트폴리오에 희망 업무를 적어 보세요.</p>}
              {!!data.items?.length && <Recommendations jobs={data.items}>
                {job => <Candidate key={job.posting_id} job={job} save={save} busy={disabled} />}
              </Recommendations>}
            </>
          )}
        </>
      )}
      {loading && <p role="status">{loading}</p>}
      {message && <p role="alert">{message}</p>}
      <div className="discoveryActions">
        <button disabled={disabled} onClick={browse}>전체 공고 보기</button>
        {!edit && !loading && (message || data?.busy || data?.incomplete) &&
          <button disabled={disabled} onClick={() => refresh()}>다시 확인</button>}
      </div>
    </section>
  );
}
