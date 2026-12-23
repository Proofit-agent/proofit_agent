"""Read-only interviews based on a saved posting or the current session's work."""
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from openai import OpenAIError
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from backend.app.agents.interview import InterviewError, InterviewInput, WorkInterviewInput, conduct, eligible_works
from backend.app.api.chat import model_error
from backend.app.api.resume import NO_STORE, _body
from backend.app.tools.interview_company import official_domain, research


class ResearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    website: str = Field(default="", max_length=500)


def install(app):
    Session = Annotated[str, Depends(app.state.current_session)]
    path = "/api/conversations/guest/{posting_id}/interview"
    running = set()

    def document_reader():
        return any(getattr(route, "path", "") == "/api/tools/document-preview" for route in app.routes)

    @app.get("/api/interview/works/options")
    def work_options(session: Session, response: Response):
        response.headers.update(NO_STORE)
        profile = app.state.profiles.get(session, "guest")
        resume = app.state.document_check.store.revision(session)
        return {"available": bool(resume) or any(eligible_works(profile)), "document_reader": document_reader()}

    @app.get(path + "/options")
    def options(session: Session, posting_id: str, response: Response):
        response.headers.update(NO_STORE)
        state = app.state.conversation_state(session, "guest", posting_id)
        if not state.get("posting"):
            raise HTTPException(404, "저장한 공고를 찾을 수 없어요.", headers=NO_STORE)
        return {"domain": official_domain(posting_id, ""),
                "document_reader": document_reader()}

    def current(session, posting_id, version):
        state = app.state.conversation_state(session, "guest", posting_id)
        posting = state.get("posting")
        if posting is None or posting.posting_id != posting_id:
            raise HTTPException(404, "저장한 공고를 찾을 수 없어요.", headers=NO_STORE)
        if posting.version != version:
            raise HTTPException(409, "공고가 변경됐어요. 최신 공고를 열어 다시 시작하세요.", headers=NO_STORE)
        return state

    async def run(session, posting_id, body, fn):
        if session in running:
            raise HTTPException(429, "진행 중인 면접 요청이 끝나면 다시 시도해 주세요.", headers=NO_STORE)
        running.add(session)
        try:
            if posting_id is None:
                return await run_in_threadpool(fn, {})
            state = await run_in_threadpool(current, session, posting_id, body.version)
            result = await run_in_threadpool(fn, state)
            await run_in_threadpool(current, session, posting_id, body.version)
            return result
        finally:
            running.discard(session)

    @app.post(path + "/company")
    async def company(session: Session, posting_id: str, request: Request, response: Response):
        response.headers.update(NO_STORE)
        body = await _body(request, ResearchInput, "공식 홈페이지 주소를 확인해 주세요.", 4096)

        def lookup(state):
            try:
                domain = official_domain(posting_id, body.website)
            except ValueError:
                raise HTTPException(422, "공식 홈페이지의 HTTPS 주소를 확인해 주세요.", headers=NO_STORE) from None
            return research(domain)

        return await run(session, posting_id, body, lookup)

    async def interview(session, posting_id, request, response):
        response.headers.update(NO_STORE)
        schema = WorkInterviewInput if posting_id is None else InterviewInput
        body = await _body(request, schema, "답변과 이력서 길이를 확인해 주세요.", 540000)

        def generate(state):
            profile = app.state.profiles.get(session, "guest")
            if posting_id is None and not body.resume.strip() and not any(eligible_works(profile)):
                raise HTTPException(409, "면접에 쓸 자료가 없어요. 내 정보에서 이력서나 포트폴리오를 등록해 주세요.",
                                    headers=NO_STORE)
            try:
                return conduct(state, profile, body)
            except OpenAIError as error:
                raise HTTPException(503, model_error(error), headers=NO_STORE) from None
            except (InterviewError, ValueError):
                raise HTTPException(503, "면접 응답을 확인하지 못했어요. 입력을 유지했으니 다시 시도해 주세요.",
                                    headers=NO_STORE) from None

        return await run(session, posting_id, body, generate)

    @app.post(path)
    async def turn(session: Session, posting_id: str, request: Request, response: Response):
        return await interview(session, posting_id, request, response)

    @app.post("/api/interview/works")
    async def work_turn(session: Session, request: Request, response: Response):
        return await interview(session, None, request, response)
