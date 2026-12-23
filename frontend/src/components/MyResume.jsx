import { useEffect, useState } from "react";
import { api } from "../lib/api.mjs";
import { guidance, summary } from "../lib/qualifications.mjs";
import { Importer } from "./Career";
import styles from "./MyResume.module.css";

const path = "/me/resume";
const limit = 20000;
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

// 내 정보의 이력서 한 부. 진단과 면접이 이 저장본을 읽는다.
// draft는 아직 저장하지 않은 글과 그 글의 바탕이 된 저장본이다(없으면 null). 다른 화면에 다녀와도 남도록 바깥에서 들고 있는다.
// saving은 저장이나 삭제가 끝나기 전에 창을 닫지 않게 알리는 ref다
export function MyResume({ draft, setDraft, rows, setRows, saving, disabled, onSaved }) {
  const [saved, setSaved] = useState(null); // 불러오기 전에는 null
  const [editing, setEditing] = useState(!!draft);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const text = draft?.text ?? saved?.body ?? "";
  const moved = !!draft && !!saved && draft.base !== saved.revision; // 고치는 동안 다른 곳에서 이력서가 바뀌었다
  const edit = (value) => setDraft(old => value === saved.body && !moved ? null : { text: value, base: old ? old.base : saved.revision });

  async function run(label, action) {
    if (busy) return;
    setBusy(label);
    setError("");
    setNote("");
    try {
      await action();
    } catch (e) {
      setError(e.status ? e.message : "연결을 확인하고 다시 시도해 주세요.");
    } finally {
      saving.current = false;
      setBusy("");
    }
  }
  const change = (label, action) => run(label, () => {
    saving.current = true;
    return action();
  });
  const load = () => run("이력서를 확인하고 있어요.", async () => {
    const data = await api(path);
    setSaved(data);
    if (!data.revision) setEditing(true);
    setRows(data.revision ? await api(path + "/checks") : []);
  });
  useEffect(() => { load(); }, []);
  const save = () => change("저장하고 있어요.", async () => {
    let data;
    try {
      data = await api(path, "PUT", { body: text, previous: draft.base });
    } catch (e) {
      if (e.status !== 409) throw e;
      return setSaved(await api(path)); // 바뀐 저장본을 보여 주고 어느 쪽을 쓸지 고르게 한다
    }
    setSaved({ body: text.trim(), revision: data.revision });
    setDraft(null);
    setEditing(false);
    setNote("저장했어요. 진단과 심층 면접에서 이 이력서를 사용해요.");
    if (data.changed) {
      onSaved();
      setRows(await api(path + "/checks").catch(() => []));
    }
  });
  const remove = () => window.confirm("저장된 이력서와 공고별 비교 결과를 삭제할까요?") && change("삭제하고 있어요.", async () => {
    await api(path + "?previous=" + encodeURIComponent(saved.revision), "DELETE");
    setSaved({ body: "", revision: null });
    setDraft(null);
    setEditing(true);
    setRows([]);
    setNote("이력서를 삭제했어요.");
  });
  const locked = disabled || !!busy || !saved;

  return <section aria-label="이력서">
    <h3>이력서</h3>
    {saved?.revision ? <p><strong>등록됨</strong> · {saved.body.length.toLocaleString()}자</p>
      : saved && <p>한 번만 등록하면 진단과 심층 면접에서 계속 사용해요.</p>}
    <details className={styles.edit} open={editing} onToggle={e => setEditing(e.currentTarget.open)}>
      <summary>{saved?.revision ? "내용 보기 · 수정" : "이력서 등록하기"}</summary>
      <Importer key={saved?.revision} only="file" limit={limit} onRead={edit} disabled={locked} />
      <textarea aria-label="이력서 본문" value={text} maxLength={limit} disabled={locked}
        onChange={e => edit(e.target.value)} placeholder="파일을 고르거나 이력서를 붙여넣으세요. 연락처는 빼도 돼요." />
      <small>저장하면 이 글을 서버에 보관하고, 저장한 공고와 AI로 비교해요.</small>
    </details>
    {moved && <div className={styles.edit} role="alert">
      <strong>고치는 동안 다른 곳에서 이력서가 {saved.revision ? "바뀌었어요." : "삭제됐어요."}</strong>
      {saved.revision && <details><summary>지금 저장된 이력서 보기</summary><p className={styles.body}>{saved.body}</p></details>}
      <div className={styles.actions}>
        <button type="button" className="plain" disabled={locked} onClick={() => setDraft(null)}>{saved.revision ? "저장된 이력서 쓰기" : "내 글 버리기"}</button>
        <button type="button" className="plain" disabled={locked} onClick={() => setDraft({ text, base: saved.revision })}>내가 고친 글 계속 쓰기</button>
      </div>
    </div>}
    <div className={styles.actions}>
      {(draft || !saved?.revision) && <button type="button" className="primary" disabled={locked || !text.trim() || !draft || moved} onClick={save}>
        {saved?.revision ? "수정한 이력서 저장" : "이력서 저장"}</button>}
      {saved?.revision && draft && !moved && <button type="button" className="plain" disabled={locked} onClick={() => setDraft(null)}>수정 취소</button>}
      {saved?.revision && !draft && <button type="button" className="plain" disabled={locked} onClick={remove}>이력서 삭제</button>}
    </div>
    <small role="status">{busy || note}</small>
    {error && <p role="alert" className="error">{error} <button type="button" className="plain" disabled={!!busy} onClick={load}>다시 불러오기</button></p>}
    {!!rows.length && <details className={styles.edit}>
      <summary>저장한 공고와 비교한 결과 · {rows.length}</summary>
      <small>판단 불가는 자료가 부족하다는 뜻이에요. 우대는 충족 1점, 부분 충족 0.5점으로 계산하고 필수 판정에는 넣지 않아요.</small>
      {rows.map(row => <Report key={row.posting_id} row={row} />)}
      {rows.some(r => !r.assessment) && <button type="button" className="plain" disabled={locked}
        onClick={() => run("다시 비교하고 있어요.", async () => setRows(await api(path + "/checks", "POST")))}>끝나지 않은 공고 다시 비교</button>}
    </details>}
  </section>;
}
