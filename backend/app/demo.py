"""총괄 뼈대를 눈으로 보는 예시. 기본은 가짜 에이전트라서 실제 실행 결과가 아니다.

    python -m backend.app.demo
    python -m backend.app.demo --real-strategy   # 지원 전략만 실제 모델로 (.env에 OPENAI_API_KEY 필요)

--real-strategy도 공고 분석, 개인 경험 분석, 적합도 검증은 가짜다. 대비 팩의 문장, 질문, 보완점만 모델이 쓴다.
"""
import argparse
import sys
from dataclasses import replace

from backend.app.agents.fake import FAKE_AGENTS, _user, example_event
from backend.app.graph.orchestrator import RETRY_ASK, Orchestrator, memory_checkpointer
from backend.app.services.outbox import MemoryOutbox
from contracts import ApprovalRequest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--real-strategy", action="store_true", help="지원 전략만 실제 모델로 바꾼다")
    agents = FAKE_AGENTS
    if parser.parse_args().real_strategy:
        from backend.app.agents.posting_extract import _load_env
        from backend.app.agents.strategy import strategy_agent

        _load_env()
        # 예제 사용자가 지금 쓰는 포트폴리오 문장. 실제 서비스에서는 사용자가 붙여넣은 문서에서 읽는다
        agents = replace(FAKE_AGENTS, strategy=strategy_agent(lambda event: _user(event.user_id)["resume_sentence"]))
    outbox = MemoryOutbox()
    app = Orchestrator(agents, outbox, memory_checkpointer())
    job, chunking = ("A-start", "edu-ai-service", 1), ("RAG-CHUNK", "RAG-TABLE")
    for title, event in (("월 | 공고를 받음", example_event("e1", *job)),
                         ("수 | 청킹 커밋을 추가함", example_event("e2", *job, chunking)),
                         ("목 | 같은 커밋을 다시 추가함", example_event("e3", *job, chunking))):
        response = app.handle(event)
        print(f"{title}\n  {response.decision.value}: {response.ask_user or response.reason}")
        if response.ask_user == RETRY_ASK:
            print(f"  이유: {response.reason}")
            return
    pack = app.state("session-1", *job[:2])["pack"]
    print(f"대비 팩\n  문장: {pack.sentence.after}")
    for q in pack.questions:
        print(f"  질문: {q.text}")
    print(f"  보완점: {pack.gap}")
    approval = app.state("session-1", *job[:2])["approval"]
    request = ApprovalRequest(approval_id=approval.approval_id, document_hash=approval.document_hash, approve=True)
    for click in ("승인", "승인을 한 번 더 누름"):
        status = app.answer("session-1", *job[:2], request).status.value
        print(f"{click}\n  {status}, 모의 지원함 {len(outbox.list('session-1'))}건")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
