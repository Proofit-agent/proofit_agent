"""POST /api/chat(#95). 세션이 있는 브라우저만 부른다.

posting_id가 있으면 이 세션에 저장된 그 공고를 바탕으로 답한다(#178). 본문은 화면이 보내지 않고 서버가 읽는다.
그 대화방의 질문과 답은 저장해 다시 열 때 보여 준다. 공고 없는 일반 대화는 저장하지 않는다.
"""
import logging
import os
from contextlib import nullcontext
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from langchain_core.exceptions import OutputParserException
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAIError
from pydantic import ValidationError

from backend.app.agents import chat
from backend.app.db import SessionGone

log = logging.getLogger(__name__)


def model_error(error):
    # 공급자 응답 본문이나 사용자 입력을 노출하지 않는다.
    if isinstance(error, APITimeoutError):
        return "AI 응답 시간이 초과됐어요. 다시 시도해 주세요."
    if isinstance(error, APIConnectionError):
        return "AI 서비스에 연결하지 못했어요. 잠시 후 다시 시도해 주세요."
    if isinstance(error, APIStatusError):
        if error.status_code == 429:
            return "AI 요청 또는 사용 한도에 도달했어요. 잠시 후에도 계속되면 관리자에게 문의해 주세요."
        if error.status_code in (401, 403, 404):
            return "AI 모델 설정이나 접근 권한을 확인해야 해요. 관리자에게 문의해 주세요."
    if isinstance(error, (ValidationError, OutputParserException)):
        return "AI 응답 형식을 확인하지 못했어요. 다시 시도해 주세요."
    if isinstance(error, OpenAIError) and not os.getenv("OPENAI_API_KEY", "").strip():
        return "서버에 AI 인증 정보가 설정되지 않았어요. 관리자에게 문의해 주세요."
    return "답을 만들지 못했어요. 잠시 후 다시 보내 주세요."


def install(app: FastAPI, current, chats) -> None:
    Session = Annotated[str, Depends(current)]
    app.state.chats = chats

    @app.post("/api/chat")
    def reply(session_id: Session, body: chat.ChatRequest) -> chat.ChatReply:
        # 다른 세션의 공고는 저장된 상태가 없어 404다
        state = app.state.conversation_state(session_id, "guest", body.posting_id) if body.posting_id else None
        if state is not None and not state.get("posting"):
            raise HTTPException(404, "대화를 찾을 수 없어요.")
        try:
            result = chat.respond(body.messages, state=state)
        except Exception as error:  # 모델 오류는 대화를 막지 않도록 다시 보내라고만 알린다
            log.warning("채팅 응답 실패 (%s)", type(error).__name__)
            raise HTTPException(502, model_error(error)) from None
        if state is not None:
            # DB는 외래 키가 지운 세션에 쓰는 것을 막는다. 메모리 저장소만 잠금을 쥐고 세션을 다시 확인한다
            try:
                with nullcontext() if chats.pool else app.state.session_guard(session_id, "guest"):
                    chats.add(session_id, body.posting_id, body.messages[-1].content, result.reply)
            except SessionGone:
                raise
            except Exception as error:  # 저장만 실패했으면 이미 만든 답은 돌려준다
                log.warning("공고 대화 저장 실패 (%s)", type(error).__name__)
        return result

    @app.get("/api/conversations/guest/{posting_id}/messages")
    def history(session_id: Session, posting_id: str) -> list[chat.ChatMessage]:
        return chats.list(session_id, posting_id)

    @app.delete("/api/conversations/guest/{posting_id}/messages", status_code=204)
    def forget(session_id: Session, posting_id: str) -> None:
        app.state.conversation_state(session_id, "guest", posting_id)  # 없는 공고에 지운 표시를 남기지 않는다
        with nullcontext() if chats.pool else app.state.session_guard(session_id, "guest"):
            chats.delete(session_id, posting_id)

    @app.get("/api/me/deleted-chats")
    def deleted(session_id: Session) -> list[str]:
        """대화를 지운 공고 ID. 화면이 공고별 대화 목록에서 뺀다. 공고는 저장한 공고에 남는다(#192)."""
        return chats.deleted(session_id)
