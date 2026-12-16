"""작업물 추가 경로(S08, S09). GitHub 링크와 붙여넣은 TIL을 본인 근거로 등록하고 보류 공고를 다시 본다.

live.create_live_app이 install로 붙인다. 쿠키 세션은 app.state.current_session으로 받고,
등록은 app.state.session_guard 안에서 해서 처리 중에 초기화된 세션에 근거가 다시 남지 않게 한다.
등록이 끝나면 잠금을 놓고 app.state.reassess로 보류 공고마다 evidence_added 사건을 보낸다.

- POST /api/users/{user_id}/works/github/preview  링크의 작성자 목록. 이메일은 내보내지 않는다
- POST /api/users/{user_id}/works/github          고른 본인 작성자의 커밋만 근거로 넣는다
- POST /api/users/{user_id}/works/til             붙여넣은 글을 본인 기록(til)으로 넣는다
- POST /api/users/{user_id}/works/reassess        재평가가 도중에 실패했을 때 지금 근거 전체로 다시 묻는다
- GET  /api/users/{user_id}/works                 등록한 본인 근거. 팀원 커밋과 팀 자료는 넣지 않는다
"""
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.db import ConversationBusy
from backend.app.services.works import MAX_TIL, Added, Works
from backend.app.tools.github import GitHub, GitHubError
from contracts import AgentResponse, Evidence, EvidenceKind, hash_evidence

OWN = (EvidenceKind.COMMIT, EvidenceKind.TIL)  # 작업물 추가로 넣는 본인 근거의 종류


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LinkInput(_Input):
    url: str = Field(min_length=1, max_length=500)


class GitHubInput(LinkInput):
    author_ids: list[str] = Field(min_length=1, max_length=20)


class TilInput(_Input):
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=MAX_TIL + 1000)  # 앞뒤 공백을 뺀 길이는 Works가 확인한다


class AuthorOut(BaseModel):
    author_id: str
    label: str
    commits: int


class PreviewOut(BaseModel):
    repo: str
    authors: list[AuthorOut]
    more: bool  # 오래된 커밋은 목록에 없다. 커밋 링크로 넣으라고 안내한다


class AddedOut(BaseModel):
    evidence_ids: list[str]  # 이번에 새로 들어가거나 바뀐 근거. 비어 있으면 다시 본 공고도 없다
    left: int = 0  # 상한 때문에 넣지 못한 본인 커밋 수. 같은 링크를 다시 넣으면 이어서 들어간다
    results: dict[str, AgentResponse] = {}  # 다시 본 공고 ID별 응답
    retry: bool = False  # 다른 요청이 같은 공고를 처리 중이라 끝까지 못 봤다. /works/reassess로 다시 묻는다


def _rejected(error: Exception) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(error)})


def install(app: FastAPI, github: GitHub) -> None:
    works = Works(app.state.profiles, github)
    Session = Annotated[str, Depends(app.state.current_session)]

    def reassess(session_id: str, user_id: str, added: Added) -> AddedOut:
        out = AddedOut(evidence_ids=added.evidence_ids, left=added.left)
        try:
            out.results = app.state.reassess(session_id, user_id, works, added)
        except ConversationBusy:
            # 근거는 이미 저장됐다. 끝까지 보지 못한 공고는 재시도에서 다시 본다
            out.retry = True
        return out

    @app.post("/api/users/{user_id}/works/github/preview")
    def preview(session_id: Session, user_id: str, body: LinkInput) -> PreviewOut:
        try:
            found = works.preview(body.url)
        except GitHubError as error:
            return _rejected(error)
        return PreviewOut(repo=found.repo, more=found.more, authors=[
            AuthorOut(author_id=a.author_id, label=a.label, commits=a.commits) for a in found.authors])

    @app.post("/api/users/{user_id}/works/github")
    def add_github(session_id: Session, user_id: str, body: GitHubInput) -> AddedOut:
        try:
            with app.state.session_guard(session_id, user_id):
                added = works.add_github(session_id, user_id, body.url, body.author_ids)
        except GitHubError as error:
            return _rejected(error)
        return reassess(session_id, user_id, added)

    @app.post("/api/users/{user_id}/works/til")
    def add_til(session_id: Session, user_id: str, body: TilInput) -> AddedOut:
        try:
            with app.state.session_guard(session_id, user_id):
                added = works.add_til(session_id, user_id, body.title, body.text)
        except ValueError as error:
            return _rejected(error)
        return reassess(session_id, user_id, added)

    @app.post("/api/users/{user_id}/works/reassess")
    def retry(session_id: Session, user_id: str) -> AddedOut:
        # 같은 작업물을 다시 넣으면 새 근거가 없어 재평가가 일어나지 않는다. 지금 근거 전체로 다시 묻는다.
        # 지금 근거로 이미 처리한 공고는 SavedPostings가 건너뛰고, 사건 ID도 같아서 두 번 처리되지 않는다
        profile = app.state.profiles.get(session_id, user_id)
        mine = [e.evidence_id for e in profile.evidence if e.kind in OWN]
        out = reassess(session_id, user_id, Added(mine, hash_evidence(profile.evidence)))
        out.evidence_ids = []  # 이번 요청으로 새로 들어간 근거는 없다
        return out

    @app.get("/api/users/{user_id}/works")
    def listed(session_id: Session, user_id: str) -> list[Evidence]:
        profile = app.state.profiles.get(session_id, user_id)
        mine = set(profile.confirmed_author_ids)
        return [e for e in profile.evidence if e.kind in OWN and e.author_id in mine]
