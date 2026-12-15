"""총괄 뼈대를 눈으로 보는 예시. 기본은 가짜 에이전트라서 실제 실행 결과가 아니다.

    python -m backend.app.demo
    python -m backend.app.demo --real-strategy   # 지원 전략만 실제 모델로 (.env에 OPENAI_API_KEY 필요)

--real-strategy도 공고 분석, 개인 경험 분석, 적합도 검증은 가짜다. 대비 팩의 문장, 질문, 보완점만 모델이 쓴다.
"""
import argparse
import sys
from dataclasses import replace

# _user, _load_env는 각 모듈의 내부 함수다. 이름이나 모양이 바뀌면 backend/tests/test_demo.py가 잡는다
from backend.app.agents.fake import FAKE_AGENTS, _user, example_event
from backend.app.agents.base import Agents
from backend.app.graph.orchestrator import RETRY_ASK, Orchestrator, memory_checkpointer
from backend.app.services.outbox import MemoryOutbox
from contracts import ApprovalRequest


def demo_agents(real_strategy: bool, llm=None) -> Agents:
    """real_strategy면 지원 전략만 실제 모델로 바꾼다. llm을 주면 그 모델을 쓴다(테스트용)."""
    if not real_strategy:
        return FAKE_AGENTS
    from backend.app.agents.posting_extract import _load_env
    from backend.app.agents.strategy import strategy_agent

    if llm is None:
        _load_env()
    # 예제 사용자가 지금 쓰는 포트폴리오 문장. 실제 서비스에서는 사용자가 붙여넣은 문서에서 읽는다
    return replace(FAKE_AGENTS, strategy=strategy_agent(lambda event: _user(event.user_id)["resume_sentence"], llm))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--real-strategy", action="store_true", help="지원 전략만 실제 모델로 바꾼다")
    run(demo_agents(parser.parse_args(argv).real_strategy))


def run(agents: Agents) -> None:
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
    print(f"대비 팩\n  문장: {pack.sentence.after if pack.sentence else '(문서 준비가 끝나 새 문장 없음)'}")
    for q in pack.questions:
        print(f"  질문: {q.text}")
    print(f"  보완점: {pack.gap}")
    approval = app.state("session-1", *job[:2])["approval"]
    if approval is None:
        print("승인할 문장 없음")
        return
    request = ApprovalRequest(approval_id=approval.approval_id, document_hash=approval.document_hash, approve=True)
    for click in ("승인", "승인을 한 번 더 누름"):
        status = app.answer("session-1", *job[:2], request).status.value
        print(f"{click}\n  {status}, 모의 지원함 {len(outbox.list('session-1'))}건")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
