import { ArrowRight } from "lucide-react";
import { actionLabels } from "../lib/chat.mjs";
import "./chat.css";

// 모델이 고른 다음 행동. 누르기 전에는 아무것도 저장하거나 분석하지 않는다.
export function ChatAction({ action, busy, onRun }) {
  const detail =
    action.type === "analyze_posting"
      ? [action.company, action.position].filter(Boolean).join(" · ")
      : action.type === "find_postings"
        ? action.query
        : action.type === "add_github"
          ? action.url
          : action.title;
  return (
    <div className="chatAction">
      <button className="plain" disabled={busy} onClick={onRun}>
        {actionLabels[action.type]}
        <ArrowRight />
      </button>
      {detail && <small>{detail}</small>}
    </div>
  );
}
