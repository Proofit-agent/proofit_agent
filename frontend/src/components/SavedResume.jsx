import { useEffect, useState } from "react";
import { api } from "../lib/api.mjs";
import { guidance, summary } from "../lib/qualifications.mjs";
import styles from "./SavedResume.module.css";

const path = "/me/resume";
const labels = { met: "충족", partial: "부분 충족", unmet: "미충족", unknown: "판단 불가" };
const sources = { resume: "이력서 기재", portfolio: "포트폴리오 기재", commit: "본인 커밋" };

function Report({ row }) {
  const { assessment: a, previous } = row;
  return <details className={styles.report}>
    <summary>{row.company} · {row.position}<strong>{a ? summary(a) : row.paused ? "자동 비교 중단 · 다시 비교해 주세요" : "비교 대기 중"}</strong></summary>
    {a && <>
      {previous && <p>이전 · {summary(previous)}</p>}
      <p>{guidance(a, previous)}</p>
      {a.findings.map(f => <div key={f.requirement_id}>
        <b data-result={f.status}>{f.level === "required" ? "필수" : "우대"} · {labels[f.status]}</b> {f.text}
        {f.source && <p>{sources[f.source]} · {f.quote} {f.url &&
          <a href={f.url} target="_blank" rel="noopener noreferrer">커밋 원문 ↗</a>}</p>}
      </div>)}
    </>}
  </details>;
}

export function SavedResume({ text, setText, disabled, loading, setLoading, onSaved }) {
  const [revision, setRevision] = useState(null);
  const [loaded, setLoaded] = useState(false);
  const [checking, setChecking] = useState(true);
  const [note, setNote] = useState("");
  const [rows, setRows] = useState([]);
  const [error, setError] = useState("");
  useEffect(() => {
    // 저장본이 있으면 버전만 알아 둔다. 입력 중인 글은 바꾸지 않는다(불러오기 없이 수정 저장해도 충돌로 막히지 않게)
    let live = true;
    api(path + "/revision")
      .then(data => { if (live) setRevision(data.revision); })
      .catch(() => { if (live) setError("저장 여부를 확인하지 못했어요. 불러오기로 다시 확인해 주세요."); })
      .finally(() => { if (live) setChecking(false); });
    return () => { live = false; };
  }, []);
  async function act(kind) {
    if (disabled || loading || checking) return;
    if (kind === "save" && revision && !loaded &&
        !window.confirm("저장된 이력서를 불러오지 않았어요. 지금 입력한 내용으로 덮어쓸까요?")) return;
    if (kind === "load" && text && !window.confirm("입력 중인 내용을 저장된 이력서로 바꿀까요?")) return;
    if (kind === "delete" && !window.confirm("저장된 이력서와 서류 비교 결과를 삭제할까요?")) return;
    setLoading(true);
    setError("");
    try {
      if (kind === "delete") {
        await api(path + "?previous=" + encodeURIComponent(revision), "DELETE");
        setRevision(null);
        setRows([]);
        if (loaded) setText("");
        setLoaded(false);
        setNote("이력서와 서류 비교 결과를 삭제했어요.");
        return;
      }
      if (kind === "load" || kind === "save") {
        const data = kind === "load" ? await api(path) : await api(path, "PUT", { body: text, previous: revision });
        setRevision(data.revision);
        if (kind === "save" && data.changed) onSaved?.();
        setLoaded(Boolean(data.revision));
        setRows([]);
        if (!data.revision) return setNote("저장된 이력서가 없어요.");
        if (kind === "load") setText(data.body);
        setNote(kind === "load" ? "저장된 이력서를 불러왔어요." : "저장했어요. 저장한 공고와 비교합니다.");
      }
      const checks = await api(path + "/checks", kind === "retry" ? "POST" : "GET");
      setRows(checks);
      if (!checks.length) setNote("이력서가 저장되어 있어요. 공고를 저장한 뒤 비교해 보세요.");
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }
  return <fieldset className={styles.box} disabled={disabled || loading || checking}>
    <legend>내 이력서 · 선택 저장</legend>
    <small>저장하면 이력서 한 부를 서버에 보관하고, 공고 저장이나 서류·작업물 변경 시 공고별로 AI가 이력서·포트폴리오를 비교해요. 연락처는 빼도 돼요.</small>
    <div className={styles.actions}>
      <button type="button" onClick={() => act("load")}>불러오기</button>
      <button type="button" disabled={!text.trim()} onClick={() => act("save")}>
        {revision ? "수정 저장 및 비교" : "저장 및 비교"}</button>
      {revision && <button type="button" onClick={() => act("delete")}>저장본 삭제</button>}
    </div>
    <small role="status">{loading ? "처리 중…" : note}</small>
    {error && <p role="alert">{error}</p>}
    {revision && <div className={styles.actions}>
      <button type="button" onClick={() => act("read")}>비교 결과 새로고침</button>
      {rows.some(r => !r.assessment) &&
        <button type="button" onClick={() => act("retry")}>미완료 공고 다시 비교</button>}
    </div>}
    {!!rows.length && <>
      <small>이력서·포트폴리오와 확인된 커밋 기준 · 판단 불가는 자료가 부족하다는 뜻이에요. 우대는 충족 1점, 부분 충족 0.5점으로 계산하며 필수 판정에는 반영하지 않아요.</small>
      {rows.map(row => <Report key={row.posting_id} row={row} />)}
    </>}
  </fieldset>;
}
