import { FileText } from "lucide-react";
import { fileType } from "../lib/resume.mjs";
import styles from "./FileCard.module.css";

// 등록한 자료를 파일 모양으로 보여 준다. 이력서와 포트폴리오 파일이 함께 쓴다
export function FileCard({ name, detail, unsaved, warning }) {
  const type = fileType(name);
  return <div className={styles.file} data-unsaved={unsaved || undefined}>
    <div className={styles.icon} aria-hidden="true"><FileText size={24} />{type && <b>{type}</b>}</div>
    <div className={styles.about}>
      <strong>{name}</strong>
      <small>{unsaved ? "아직 저장하지 않았어요" : "저장됨"}{detail && " · " + detail}</small>
      {warning && <small role="alert">{warning}</small>}
    </div>
  </div>;
}

// 저장하기 전의 파일. 읽은 글은 접어 둔다
export function PickedFile({ name, text, warning }) {
  return <>
    <FileCard name={name} detail={"글 " + text.length.toLocaleString() + "자"} unsaved warning={warning} />
    <details className={styles.read}>
      <summary>읽은 내용 확인</summary>
      <p className="original">{text}</p>
    </details>
  </>;
}
