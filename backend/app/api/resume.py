"""로그인/게스트 세션에서 이력서와 공고를 받아 저장 없이 비교한다."""
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from openai import OpenAIError
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool

from backend.app.agents.resume_review import MAX_DOCUMENT, ResumeReview, ResumeReviewError, review_resume

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DOCUMENT)]
# JSON escapes can encode one non-BMP character as two six-byte escapes.
MAX_REQUEST_BYTES = 2 * MAX_DOCUMENT * 12 + 512
NO_STORE = {"Cache-Control": "no-store"}


class ResumeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resume: Text
    posting: Text


def install(app: FastAPI) -> None:
    Session = Annotated[str, Depends(app.state.current_session)]
    # 큰 모델 호출을 최대 4번 하므로 세션마다 한 번에 하나만 진단한다(이 서버 인스턴스 기준).
    running: set[str] = set()

    @app.post("/api/tools/resume-review")
    async def review(session: Session, request: Request, response: Response) -> ResumeReview:
        response.headers.update(NO_STORE)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_REQUEST_BYTES:
                raise HTTPException(413, "이력서나 공고가 너무 길어요.", headers=NO_STORE)
            data.extend(chunk)
        try:
            body = ResumeInput.model_validate_json(data)
        except ValidationError:
            # 기본 422 응답에 입력한 개인 문서가 그대로 포함되지 않게 한다.
            raise HTTPException(422, "이력서와 공고를 각각 1~20,000자로 입력해 주세요.", headers=NO_STORE) from None
        if session in running:
            raise HTTPException(429, "이미 이력서를 진단하고 있어요. 끝난 뒤 다시 시도해 주세요.", headers=NO_STORE)
        running.add(session)
        try:
            return await run_in_threadpool(review_resume, body.resume, body.posting)
        except (ResumeReviewError, OpenAIError):
            # OpenAIError는 API 오류와 구조화 출력의 길이 초과·콘텐츠 필터 중단을 함께 포함한다.
            raise HTTPException(503, "이력서 진단을 완료하지 못했어요. 입력을 확인하고 다시 시도해 주세요.",
                                headers=NO_STORE) from None
        finally:
            running.discard(session)
