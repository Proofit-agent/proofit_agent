"""총괄 뼈대를 눈으로 보는 예시. 가짜 에이전트라서 실제 실행 결과가 아니다.

    python -m backend.app.demo
"""
import sys

from backend.app.agents.fake import FAKE_AGENTS, example_event
from backend.app.graph.orchestrator import Orchestrator, memory_checkpointer
from backend.app.services.outbox import MemoryOutbox
from contracts import ApprovalRequest


def main() -> None:
    outbox = MemoryOutbox()
    app = Orchestrator(FAKE_AGENTS, outbox, memory_checkpointer())
    job, chunking = ("A-start", "edu-ai-service", 1), ("RAG-CHUNK", "RAG-TABLE")
    for title, event in (("월 | 공고를 받음", example_event("e1", *job)),
                         ("수 | 청킹 커밋을 추가함", example_event("e2", *job, chunking)),
                         ("목 | 같은 커밋을 다시 추가함", example_event("e3", *job, chunking))):
        response = app.handle(event)
        print(f"{title}\n  {response.decision.value}: {response.ask_user or response.reason}")
    state = app.state("session-1", *job[:2])
    print(f"대비 팩\n  {state['pack'].sentence.after}\n  질문 {len(state['pack'].questions)}개")
    approval = state["approval"]
    request = ApprovalRequest(approval_id=approval.approval_id, document_hash=approval.document_hash, approve=True)
    for click in ("승인", "승인을 한 번 더 누름"):
        status = app.answer("session-1", *job[:2], request).status.value
        print(f"{click}\n  {status}, 모의 지원함 {len(outbox.list('session-1'))}건")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
