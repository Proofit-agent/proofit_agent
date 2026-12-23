import { useEffect, useRef } from "react";
import { Ellipsis, Trash2 } from "lucide-react";
import styles from "./RoomMenu.module.css";

// 사이드바의 공고별 대화 한 줄에 붙는 ⋯ 메뉴(#178)
export function RoomMenu({ title, disabled, onDelete }) {
  const box = useRef(null);
  useEffect(() => {
    const outside = e => { if (box.current?.open && !box.current.contains(e.target)) box.current.open = false; };
    const escape = e => {
      if (e.key !== "Escape" || !box.current?.open) return;
      box.current.open = false;
      box.current.querySelector("summary").focus();
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, []);
  return <details ref={box} className={styles.menu} name="room-menu" onBlur={e => { // Tab으로 벗어나면 닫는다
    if (e.relatedTarget && !box.current.contains(e.relatedTarget)) box.current.open = false;
  }}>
    <summary aria-label={title + " 대화 메뉴"} aria-disabled={disabled || undefined} onClick={e => disabled && e.preventDefault()}>
      <Ellipsis aria-hidden="true" />
    </summary>
    <div>
      <button type="button" disabled={disabled} onClick={() => { box.current.open = false; onDelete(); }}>
        <Trash2 aria-hidden="true" />대화 삭제
      </button>
    </div>
  </details>;
}
