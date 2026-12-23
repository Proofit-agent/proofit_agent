import { useEffect, useRef } from "react";
import { ChevronDown } from "lucide-react";
import "./dropdown.css";

// 여러 개를 고를 수 있는 드롭박스. groups는 [[묶음 이름, [[값, 표시할 이름, 건수], ...]], ...]이다
export function Dropdown({ label, groups, values, change, name, empty = "전체", disabled = false, max = Infinity, children }) {
  const box = useRef(null);
  useEffect(() => {
    const outside = e => { if (box.current?.open && !box.current.contains(e.target)) box.current.open = false; };
    const escape = e => {
      if (e.key !== "Escape" || !box.current?.open) return;
      e.preventDefault(); // 바깥 창은 닫지 않고 목록만 닫는다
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
  const shown = v => names.get(v) || v;
  const names = new Map(groups.flatMap(([, options]) => options.map(([value, text]) => [value, text])));
  return <div className="dropdown">
    <span>{label}</span>
    <details ref={box} name={name} onBlur={e => { // Tab으로 목록을 벗어나면 닫는다
      if (e.relatedTarget && !box.current.contains(e.relatedTarget)) box.current.open = false;
    }}>
      <summary aria-label={label + ": " + (values.map(shown).join(", ") || empty)} aria-disabled={disabled || undefined} className={values.length ? "chosen" : ""}
        onClick={e => disabled && e.preventDefault()}>
        <span>{values.map(shown).join(", ") || empty}</span><ChevronDown aria-hidden="true" />
      </summary>
      <div className="options" onKeyDown={e => { // 양식 안에서 Enter가 바로 저장하지 않고 고르게 한다
        if (e.key === "Enter" && e.target.type === "checkbox") { e.preventDefault(); e.target.click(); }
      }}>
        {groups.map(([title, options]) => <fieldset key={title} disabled={disabled}>
          {title && <legend>{title}</legend>}
          {options.map(([value, text, count]) => <label key={value}>
            <input type="checkbox" checked={values.includes(value)} disabled={!values.includes(value) && values.length >= max}
              onChange={e => change(e.target.checked ? [...values, value] : values.filter(v => v !== value))} />
            {text}{count > 0 && <small>{count}</small>}
          </label>)}
        </fieldset>)}
        {children}
      </div>
    </details>
  </div>;
}

// 저장한 공고 하나를 고른다. 고르기만 하고 실행은 옆 버튼에서 한다
export function PostingSelect({ posts, value, change, label, disabled, children }) {
  return <label className="postingSelect">{label}
    <select value={value} disabled={disabled} onChange={e => change(e.target.value)}>
      {!value && <option value="">공고를 골라 주세요</option>}
      {posts.map(p => <option key={p.posting_id} value={p.posting_id}>{p.company} · {p.position}</option>)}
      {children}
    </select>
  </label>;
}
