"""POST /api/chat(#95). 세션이 있는 브라우저만 부른다. 서버는 대화를 저장하지 않는다."""
import logging
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException

from backend.app.agents import chat

log = logging.getLogger(__name__)


def install(app: FastAPI, current) -> None:
    Session = Annotated[str, Depends(current)]

    @app.post("/api/chat")
    def reply(session_id: Session, body: chat.ChatRequest) -> chat.ChatReply:
        try:
            return chat.respond(body.messages)
        except Exception as error:  # 모델 오류는 대화를 막지 않도록 다시 보내라고만 알린다
            log.warning("채팅 응답 실패 (%s)", type(error).__name__)
            raise HTTPException(502, "답을 만들지 못했어요. 잠시 후 다시 보내 주세요.") from None
