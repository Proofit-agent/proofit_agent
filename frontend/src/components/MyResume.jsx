import { useEffect, useState } from "react";
import { FileText } from "lucide-react";
import { api } from "../lib/api.mjs";
import { guidance, summary } from "../lib/qualifications.mjs";
import { fileType, nextDraft, typedDraft } from "../lib/resume.mjs";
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

const nameOf = (file) => file || "내 이력서"; // 직접 입력했거나 이름을 남기기 전에 저장한 이력서

// 이력서를 파일 모양으로 보여 준다. 읽은 글은 아래 접힌 칸에서만 보인다
function ResumeFile({ file, count, unsaved, warning }) {
  const type = fileType(file);
  return <div className={styles.file} data-unsaved={unsaved || undefined}>
    <span className={styles.icon} aria-hidden="true"><FileText size={24} />{type && <b>{type}</b>}</span>
    <div>
      <strong>{nameOf(file)}</strong>
      <small>{unsaved ? "아직 저장하지 않았어요" : "저장됨"} · 글 {count.toLocaleString()}자</small>
      {warning && <small role="alert">{warning}</small>}
    </div>
  </div>;
}

// 내 정보의 이력서 한 부. 진단과 면접이 이 저장본을 읽는다.
// draft는 아직 저장하지 않은 글과 파일 이름, 그 바탕이 된 저장본이다(없으면 null). 다른 화면에 다녀와도 남도록 바깥에서 들고 있는다.
// saving은 저장이나 삭제가 끝나기 전에 창을 닫지 않게 알리는 ref다
export function MyResume({ draft, setDraft, rows, setRows, saving, disabled, onSaved }) {
  const [saved, setSaved] = useState(null); // 불러오기 전에는 null
  const [editing, setEditing] = useState(!!draft && !draft.file); // 직접 쓰던 글은 펼쳐 둔다
  const [picking, setPicking] = useState(false); // 저장된 이력서를 다른 파일로 바꾸는 중
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const text = draft?.text ?? saved?.body ?? "";
  const moved = !!draft && !!saved && draft.base !== saved.revision; // 고치는 동안 다른 곳에서 이력서가 바뀌었다
  const file = draft ? draft.file : saved?.file_name;
  const shown = !!saved?.revision || !!draft?.file; // 파일 모양으로 보여 줄 이력서가 있다
  const write = (value) => setDraft(old => typedDraft(old, saved, value, moved));
  function pick(value, name, warning) {
    const next = nextDraft(draft, saved, { text: value, file: name, warning }, moved);
    setDraft(next);
    setPicking(false);
    setEditing(false);
    setError("");
    setNote(next ? "파일을 읽었어요. 저장하면 이 이력서를 사용해요." : "지금 저장된 이력서와 같은 파일이에요.");
  }
  function cancel() {
    setDraft(null);
    setPicking(false);
    setEditing(false);
    setNote("");
  }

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
    setRows(data.revision ? await api(path + "/checks") : []);
  });
  useEffect(() => { load(); }, []);
  const save = () => change("저장하고 있어요.", async () => {
    let data;
    try {
      data = await api(path, "PUT", { body: text, previous: draft.base, file_name: draft.file });
    } catch (e) {
      if (e.status !== 409) throw e;
      return setSaved(await api(path)); // 바뀐 저장본을 보여 주고 어느 쪽을 쓸지 고르게 한다
    }
    setSaved({ body: text.trim(), revision: data.revision, file_name: draft.file });
    cancel();
    setNote("저장했어요. 진단과 심층 면접에서 이 이력서를 사용해요.");
    if (data.changed) {
      onSaved();
      setRows(await api(path + "/checks").catch(() => []));
    }
  });
  const remove = () => window.confirm("저장된 이력서와 공고별 비교 결과를 삭제할까요?") && change("삭제하고 있어요.", async () => {
    await api(path + "?previous=" + encodeURIComponent(saved.revision), "DELETE");
    setSaved({ body: "", revision: null, file_name: null });
    cancel();
    setRows([]);
    setNote("이력서를 삭제했어요.");
  });
  const locked = disabled || !!busy || !saved;

  return <section aria-label="이력서">
    <h3>이력서</h3>
    {shown ? <ResumeFile file={file} count={text.length} unsaved={!!draft} warning={draft?.warning} />
      : saved && <p>한 번만 등록하면 진단과 심층 면접에서 계속 사용해요.</p>}
    {draft && saved?.revision && !moved && <p className={styles.current}>지금 저장된 이력서 · {nameOf(saved.file_name)}</p>}
    {/* 저장본이 바뀌면 새로 만들어, 읽던 파일이 뒤늦게 들어오지 않게 한다 */}
    {saved && (!shown || picking) && <Importer key={saved.revision} only="file" limit={limit} onRead={pick} disabled={locked} />}
    {(saved || draft) && <><details className={styles.edit} open={editing} onToggle={e => setEditing(e.currentTarget.open)}>
      <summary>{shown ? "읽은 내용 확인 · 수정" : "파일 없이 직접 입력하기"}</summary>
      <textarea aria-label="이력서 본문" value={text} maxLength={limit} disabled={locked}
        onChange={e => write(e.target.value)} placeholder="이력서를 붙여넣으세요. 연락처는 빼도 돼요." />
    </details>
    <small className={styles.current}>{shown ? "원본 파일은 저장하지 않아요. 파일 이름과 읽은 글만 서버에 보관하고, 저장한 공고와 AI로 비교해요."
      : "저장하면 파일 이름과 읽은 글을 서버에 보관하고, 저장한 공고와 AI로 비교해요."}</small></>}
    {moved && <div className={styles.edit} role="alert">
      <strong>고치는 동안 다른 곳에서 이력서가 {saved.revision ? "바뀌었어요." : "삭제됐어요."}</strong>
      {saved.revision && <details><summary>지금 저장된 이력서 보기</summary><p className={styles.body}>{saved.body}</p></details>}
      <div className={styles.actions}>
        <button type="button" className="plain" disabled={locked} onClick={cancel}>{saved.revision ? "저장된 이력서 쓰기" : "내 글 버리기"}</button>
        <button type="button" className="plain" disabled={locked} onClick={() => setDraft({ ...draft, base: saved.revision })}>내가 고친 글 계속 쓰기</button>
      </div>
    </div>}
    <div className={styles.actions}>
      {draft && <button type="button" className="primary" disabled={locked || !text.trim() || moved} onClick={save}>
        {saved?.revision ? "바꾼 이력서 저장" : "이력서 저장"}</button>}
      {shown && !moved && <button type="button" className="plain" disabled={locked} aria-expanded={picking} onClick={() => setPicking(!picking)}>
        {picking ? "파일 고르기 닫기" : "다른 파일로 바꾸기"}</button>}
      {draft && !moved && <button type="button" className="plain" disabled={locked} onClick={cancel}>취소</button>}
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
