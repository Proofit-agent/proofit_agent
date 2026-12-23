"""내 정보의 이력서 한 부. 화면은 진단과 심층 면접을 시작할 때 이 저장본을 읽어 보낸다."""
from typing import Annotated
from uuid import UUID

from fastapi import BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, StringConstraints

from backend.app.api.resume import MAX_REQUEST_BYTES, NO_STORE, Text, _body


class Save(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: Text
    previous: UUID | None
    file_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None


def install(app, store, postings):
    from backend.app.services.document_check import DocumentCheck

    checks = DocumentCheck(app, store, postings)
    app.state.document_check = checks
    Session = Annotated[str, Depends(app.state.current_session)]
    path = "/api/me/resume"

    @app.get(path + "/revision")
    def revision(session: Session, response: Response):
        response.headers.update(NO_STORE)
        with app.state.session_guard(session, "guest"):
            return {"revision": store.revision(session)}

    @app.get(path)
    def read(session: Session, response: Response):
        response.headers.update(NO_STORE)
        with app.state.session_guard(session, "guest"):
            item = store.get(session)
        return {"body": item.body if item else "", "revision": item.revision if item else None,
                "file_name": item.file_name if item else None}

    def update(session, text, previous, file_name=None):
        with app.state.session_guard(session, "guest"):
            try:
                return store.save(session, text, str(previous) if previous else None, file_name)
            except ValueError as exc:
                raise HTTPException(409, str(exc), headers=NO_STORE) from None

    @app.put(path)
    async def save(session: Session, request: Request, response: Response, tasks: BackgroundTasks):
        response.headers.update(NO_STORE)
        data = await _body(request, Save, "이력서를 1~20,000자로 입력해 주세요.", MAX_REQUEST_BYTES)
        if "\0" in data.body + (data.file_name or ""):
            raise HTTPException(422, "이력서 내용을 확인해 주세요.", headers=NO_STORE)
        item, changed = await run_in_threadpool(update, session, data.body, data.previous, data.file_name)
        if changed:
            await run_in_threadpool(checks.schedule, tasks, session)
        return {"revision": item.revision, "changed": changed}

    @app.get(path + "/checks")
    def results(session: Session, response: Response):
        response.headers.update(NO_STORE)
        return checks.read(session)

    @app.post(path + "/checks")
    def retry(session: Session, response: Response):
        response.headers.update(NO_STORE)
        checks.refresh(session, limit=3)
        return checks.read(session)

    @app.delete(path)
    def delete(session: Session, previous: UUID, response: Response):
        response.headers.update(NO_STORE)
        update(session, None, previous)
        return {"revision": None}
