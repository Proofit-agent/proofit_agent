"""저장한 공고 상세에서 작업물 전체를 이 공고에 맞춘 포트폴리오 제안을 보여 준다(#142).

작업물 순서는 모델 없이 정한다(services/portfolio_order). 제안 문구를 만들지 못해도 순서는 보여 준다.
이미 저장된 적합도 결과(matches)를 읽기만 한다. 다시 판단하지 않고, 대화 상태·승인·모의 지원함도 바꾸지 않는다.
제안은 저장하지 않아서 수락·거절을 기록하지 않는다.
"""
import logging
import uuid
from typing import Annotated, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Response
from openai import OpenAIError
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend.app.agents.base import AgentFailure
from backend.app.agents.portfolio import write_review
from backend.app.api.resume import NO_STORE, OWN_KINDS, SupportEvidence, SupportRequirement
from backend.app.services.portfolio_order import work_order
from backend.app.services.profiles import joined_materials
from contracts import EvidenceKind, MatchStatus, SuggestionKind

log = logging.getLogger(__name__)
NOT_READY = "아직 이 공고의 요건별 판단이 끝나지 않았어요. 공고 분석이 끝난 뒤 다시 시도해 주세요."
PROVEN = {MatchStatus.CONFIRMED, MatchStatus.PARTIAL}  # 자료로 확인된 판정


class SuggestionOut(BaseModel):
    """제안 하나와 화면에서 확인할 공고 요건·본인 근거 원문."""

    suggestion_id: str
    kind: SuggestionKind
    text: str
    document_location: Optional[str]
    requirements: list[SupportRequirement]
    evidence: list[SupportEvidence]


class WorkOut(BaseModel):
    """포트폴리오에 놓을 작업물 하나. 저장소, 또는 등록한 링크나 파일이다."""

    title: str
    kind: Literal["github", "material"]
    requirements: list[SupportRequirement]  # 이 작업물이 보여 주는 요건. 비어 있고 compared면 뒤로 둔다
    compared: bool  # 거짓이면 판단한 뒤에 추가되거나 바뀐 근거가 있다. 요건이 비어 있어도 맞지 않는다는 뜻이 아니다


class PortfolioReviewOut(BaseModel):
    posting_id: str
    posting_version: int
    has_document: bool  # 등록한 링크나 파일과도 비교했는지
    order: list[WorkOut]  # 이 공고에 추천하는 작업물 순서
    suggestions: list[SuggestionOut]
    suggestions_failed: bool = False  # 제안 문구를 만들지 못해 순서만 담았다. 제안할 것이 없다는 뜻이 아니다


def review_for(state: dict, profile) -> PortfolioReviewOut:
    posting = state["posting"]
    # 정정 공고를 분석하는 중이거나 도중에 멈췄으면 posting은 새 버전, matches는 이전 버전이다.
    # 새 문구에 옛 판정을 붙이지 않는다(S03)
    if state.get("done_posting") != posting:
        raise HTTPException(409, NOT_READY, headers=NO_STORE)
    # 저장된 판정이 오래됐어도 지금 확인된 본인 작성자의 근거만 쓴다(S09)
    mine = set(profile.confirmed_author_ids)
    evidence = [e for e in state.get("evidence") or [] if e.kind in OWN_KINDS and e.author_id in mine]
    own = {e.evidence_id: e for e in evidence}
    requirements = {r.requirement_id: r for r in posting.requirements}
    matches = []
    for match in state.get("matches") or []:
        kept = [i for i in match.evidence_ids if i in own]
        # 확인됨·일부는 커밋이나 PR이, 본인 진술은 본인 기록이 남아 있어야 한다. 빠졌으면 다시 평가하기 전까지 말하지 않는다.
        # "근거 없음"으로 바꾸면 이미 한 일을 새 작업물로 잘못 권한다
        if match.status in PROVEN:
            supported = any(own[i].kind != EvidenceKind.TIL for i in kept)
        else:
            supported = bool(kept) or match.status == MatchStatus.UNVERIFIED
        if match.requirement_id in requirements and supported:
            matches.append(match.model_copy(update={"evidence_ids": kept}))
    if not matches:
        raise HTTPException(409, NOT_READY, headers=NO_STORE)
    current = [e for e in profile.evidence if e.kind in OWN_KINDS and e.author_id in mine]
    # 판단한 뒤에 추가되거나 내용이 바뀐 근거. 저장된 판정은 이 내용을 보지 않았다.
    # 제목만 바꿔도 version이 달라지므로 본문으로 견준다
    new = {e.evidence_id for e in current if e.evidence_id not in own or own[e.evidence_id].excerpt != e.excerpt}
    document, written = joined_materials(profile)
    if document:
        # 적합도 결과는 자료마다 적힌 곳을 남긴다. 제안은 자료를 이어 붙인 문서를 보므로 그 문서의 ID를 더한다.
        # 길이 제한으로 잘린 자료와 내용이 바뀐 자료는 그 설명이 지금 문서에 있다고 볼 수 없어 뺀다
        written -= new
        matches = [m.model_copy(update={"documented_ids": [*m.documented_ids, document.evidence_id]})
                   if written.intersection(m.documented_ids) and document.evidence_id not in m.documented_ids else m
                   for m in matches]
    failure = None
    try:
        suggestions = write_review(posting, matches, evidence, document, review_id=uuid.uuid4().hex).suggestions
    except (AgentFailure, OpenAIError) as error:
        failure, suggestions = error, []
    status = {m.requirement_id: m.status for m in matches}
    first = next((s.evidence_ids for s in suggestions if s.kind == SuggestionKind.LEAD), [])
    works = work_order(posting, matches, [*evidence, *current], first, new)
    if failure:
        if all(w.compared and not w.requirements for w in works):
            raise failure  # 보여 줄 순서도, 비교를 기다리는 작업물도 없다
        log.warning("포트폴리오 제안 문구 실패, 순서만 보냄 (%s)", type(failure).__name__)
    return PortfolioReviewOut(
        posting_id=posting.posting_id, posting_version=posting.version, has_document=document is not None,
        suggestions_failed=failure is not None,
        order=[WorkOut(title=w.title, kind=w.kind, compared=w.compared, requirements=[
            SupportRequirement(requirement_id=i, text=requirements[i].text, level=requirements[i].level, status=s)
            for i, s in w.requirements]) for w in works],
        suggestions=[SuggestionOut(
            suggestion_id=s.suggestion_id, kind=s.kind, text=s.text, document_location=s.document_location,
            requirements=[SupportRequirement(requirement_id=i, text=requirements[i].text, level=requirements[i].level,
                                             status=status[i]) for i in s.requirement_ids],
            evidence=[SupportEvidence(**own[i].model_dump(include=set(SupportEvidence.model_fields)))
                      for i in s.evidence_ids]) for s in suggestions])


def install(app: FastAPI) -> None:
    Session = Annotated[str, Depends(app.state.current_session)]
    # 모델 호출이 길어 세션마다 한 번에 하나만 만든다(이 서버 인스턴스 기준)
    running: set[str] = set()

    @app.post("/api/conversations/{user_id}/{posting_id}/portfolio-review")
    async def portfolio_review(session: Session, user_id: str, posting_id: str, response: Response) -> PortfolioReviewOut:
        response.headers.update(NO_STORE)
        if session in running:
            raise HTTPException(429, "이미 포트폴리오 제안을 만들고 있어요. 끝난 뒤 다시 시도해 주세요.", headers=NO_STORE)
        running.add(session)
        try:
            # 다른 세션의 공고는 대화가 없어 404다(S10)
            state = await run_in_threadpool(app.state.conversation_state, session, user_id, posting_id)
            if state.get("posting") is None:
                raise HTTPException(404, "대화를 찾을 수 없어요.", headers=NO_STORE)
            profile = await run_in_threadpool(app.state.profiles.get, session, user_id)
            return await run_in_threadpool(review_for, state, profile)
        except (AgentFailure, OpenAIError) as error:
            log.warning("포트폴리오 제안 실패 (%s)", type(error).__name__)
            raise HTTPException(503, "포트폴리오 제안을 완료하지 못했어요. 잠시 후 다시 시도해 주세요.",
                                headers=NO_STORE) from None
        finally:
            running.discard(session)
