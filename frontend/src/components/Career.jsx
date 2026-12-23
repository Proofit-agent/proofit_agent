import { useEffect, useRef, useState } from "react";
import { ChevronDown, GitBranch, Link2, Plus, Upload } from "lucide-react";
import { api, conversation, works } from "../lib/api.mjs";
import { connectedRepos } from "../lib/github.mjs";
import { category, facets, linkProblem, matching } from "../lib/career.mjs";
import "./career.css";

// loading: 선택지는 공고에서 만들므로 목록이 오기 전에는 항목을 열지 못하게 한다
export function JobFilters({ jobs, query, search, selected, change, loading = false }) {
  return <div className="jobFilters">
    <input type="search" placeholder="기업명 또는 직무 검색" aria-label="공고 검색" value={query} onChange={e => search(e.target.value)} />
    {Object.entries(facets).map(([key, label]) => {
      const values = selected[key] || [];
      const options = [...new Set([...jobs.map(j => category(j, key)), ...values])].sort();
      return <details key={key}>
        <summary aria-disabled={loading || undefined} onClick={e => loading && e.preventDefault()}>{label}{values.length > 0 && " · " + values.length}<ChevronDown size={14} /></summary>
        <div>{options.map(o => <label key={o}>
          <input type="checkbox" checked={values.includes(o)} onChange={e => change({ ...selected,
            [key]: e.target.checked ? [...values, o] : values.filter(v => v !== o) })} />{o}
        </label>)}</div>
      </details>;
    })}
    <button type="button" className="plain" onClick={() => { search(""); change({}); }}>초기화</button>
    <small role="status">{loading ? "불러오는 중…" : matching(jobs, query, selected).length + "건"}</small>
  </div>;
}

export function Recommendations({ jobs, children }) {
  const [query, search] = useState("");
  const [selected, change] = useState({});
  const results = matching(jobs, query, selected);
  return <>
    <JobFilters {...{ jobs, query, search, selected, change }} />
    {results.length ? results.map(children) : <p>조건에 맞는 추천 공고가 없어요.</p>}
  </>;
}

const sources = [
  ["github", "GitHub", "공개 프로필 · 저장소 · 커밋", GitBranch],
  ["link", "링크", "블로그 · 웹사이트 · 온라인 포트폴리오", Link2],
  ["file", "파일", "PDF · DOCX · TXT · MD", Upload],
];

function Disconnect({ label, note, busy, run }) {
  const [asking, ask] = useState(false);
  if (!asking) return <button type="button" className="plain" disabled={busy} onClick={() => ask(true)}>{label}</button>;
  return <div role="group" aria-label={label + " 확인"}>
    <p>{note}</p>
    <div className="row">
      <button type="button" className="plain" disabled={busy} onClick={() => { ask(false); run(); }}>해제하기</button>
      <button type="button" className="plain" disabled={busy} onClick={() => ask(false)}>취소</button>
    </div>
  </div>;
}

const kept = "이미 모의 지원함에 저장한 문장은 남아요.";

// 연결한 계정과 저장소(#148). 계정은 자동 확인을 등록한 프로필이다
function Connected({ login, items, busy, disconnect, stopWatching }) {
  const repos = connectedRepos(items);
  if (!login && !repos.length) return null;
  return <section aria-label="연결된 GitHub">
    <h3>연결된 GitHub</h3>
    {login && <div className="connected">
      <strong>@{login}</strong> <small>새 커밋 자동 확인 중</small>
      <div className="row">
        <button type="button" className="plain" disabled={busy} onClick={stopWatching}>자동 확인 끄기</button>
        <Disconnect label="계정 연결 해제" busy={busy} run={() => disconnect({ account: true })}
          note={"자동 확인을 끄고 @" + login + " 계정의 커밋을 모두 해제해요. 이 커밋을 쓴 결과와 승인 대기도 거둬요. " + kept} />
      </div>
    </div>}
    {repos.map(({ repo, commits }) => <div className="connected" key={repo}>
      <strong>{repo}</strong> <small>커밋 {commits}개</small>
      <Disconnect label="저장소 연결 해제" busy={busy} run={() => disconnect({ repo })}
        note={"이 저장소의 커밋 " + commits + "개를 해제하고, 새 커밋도 자동으로 넣지 않아요. 이 커밋을 쓴 결과와 승인 대기도 거둬요. " + kept} />
    </div>)}
  </section>;
}

export function Library({ choose, items, busy, login, disconnect, stopWatching }) {
  return <section className="connections">
    <p>등록한 자료를 모아 공고마다 포트폴리오 순서를 추천해요. GitHub는 본인 커밋만 확인하고, 링크와 파일은 한 번만 읽어요.</p>
    {sources.map(([id, label, hint, Icon]) =>
      <button className="item" key={id} disabled={busy} onClick={() => choose(id)}>
        <Icon /><span>{label}<small>{hint}</small></span><Plus />
      </button>)}
    <Connected {...{ login, items, busy, disconnect, stopWatching }} />
    <h3>등록한 자료 · {items.length}</h3>
  </section>;
}

function encode(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, data: reader.result.split(",")[1] });
    reader.onerror = () => reject(Error("파일을 읽을 수 없어요."));
    reader.readAsDataURL(file);
  });
}

// only: "link"나 "file"이면 그 입력만 보인다. 없으면 둘 다 보인다
export function Importer({ onRead, limit, disabled, only }) {
  const [url, setUrl] = useState("");
  const [loading, setLoading] = useState(false);
  const [note, setNote] = useState("");
  const live = useRef(false);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  async function load(file) {
    if (disabled || loading) return;
    setLoading(true);
    try {
      if (file && file.size > 3 * 1024 ** 2) throw Error("3MB 이하의 파일을 선택하세요.");
      if (!file && linkProblem(url)) throw Error(linkProblem(url));
      const { text, warning } = await api("/tools/document-preview", "POST", file ? await encode(file) : { url: url.trim() });
      if (!live.current) return;
      if (text.length > limit) throw Error("본문이 " + limit.toLocaleString() + "자를 넘어요. 파일을 나눠 주세요.");
      onRead(text, file?.name || url.trim());
      setNote(warning || "가져온 본문을 확인해 주세요. " + text.length.toLocaleString() + "자");
    } catch (e) { setNote(e.message); }
    finally { setLoading(false); }
  }
  return <fieldset className="importer" disabled={disabled || loading}
    onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); if (e.dataTransfer.files.length) load(e.dataTransfer.files[0]); }}
    onPaste={e => { if (e.clipboardData.files.length) { e.preventDefault(); load(e.clipboardData.files[0]); } }}>
    <legend>{only === "link" ? "링크에서 가져오기" : only === "file" ? "파일에서 가져오기" : "링크 또는 파일에서 가져오기"}</legend>
    {only !== "file" && <div><input type="text" inputMode="url" aria-label="공개 링크" placeholder="https://" value={url}
      onChange={e => setUrl(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); if (url.trim()) load(); } }} />
      <button type="button" className="plain" disabled={!url.trim()} onClick={() => load()}>가져오기</button></div>}
    {only !== "link" && <label>파일 선택 · 드롭 · 붙여넣기
      <input type="file" accept=".pdf,.docx,.txt,.md" onChange={e => { if (e.target.files.length) load(e.target.files[0]); e.target.value = ""; }} />
    </label>}
    <small>{only === "link" ? "로그인 없이 열리는 공개 페이지만 읽을 수 있어요. 본문이 보이지 않는 페이지는 PDF로 내보내 파일로 등록해 주세요."
      : "PDF · DOCX · TXT · MD / 최대 3MB. 원본 파일은 저장하지 않아요. PDF는 60쪽까지 글자만 분석해요. 동적 페이지는 PDF로 내보내 주세요."}</small>
    <p role="status">{loading ? "본문을 읽고 있어요…" : note}</p>
  </fieldset>;
}
