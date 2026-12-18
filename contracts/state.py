"""공통 상태: LangGraph 단계 사이에 넘기는 값과 그 안에 담기는 공고, 근거, 준비 기록.

각 값은 담당 쪽 단계만 채우고 상대방은 읽기만 한다. 단계는 바뀐 값만 반환한다.
"""
import hashlib
from collections.abc import Iterable
from enum import Enum
from typing import Optional, TypedDict

from pydantic import AwareDatetime, Field

from .event import Contract, Event
from .response import Approval, Citation, Decision, PrepPack, RequirementMatch


class RequirementLevel(str, Enum):
    REQUIRED = "required"  # 필수
    PREFERRED = "preferred"  # 우대
    TECH = "tech"  # 사용 기술


class EvidenceKind(str, Enum):
    COMMIT = "commit"
    PR = "pr"
    # 본인이 쓴 학습·작업 기록(TIL, 블로그 글, 노션 기록 등). 어디서 왔는지는 location과 url에 남긴다.
    # 작성자를 커밋처럼 확인할 수 없어 출처와 상관없이 본인 진술(self_reported)까지만 인정한다
    TIL = "til"
    TEAM_DOC = "team_doc"
    PORTFOLIO = "portfolio"  # 사용자가 붙여넣은 제출용 포트폴리오 문서. 본인이 정리한 소개라 요건의 근거로 쓰지 않는다


class Requirement(Contract):
    requirement_id: str  # 공고 버전이 올라가도 의미가 같으면 같은 값. 의미가 바뀌면 새 값
    text: str
    level: RequirementLevel


class Posting(Contract):
    posting_id: str
    version: int = Field(ge=1)
    company: str
    position: str
    requirements: list[Requirement]
    deadline: Optional[AwareDatetime] = None  # 없으면 상시채용
    raw_text: str  # 인용을 확인할 원문


class Evidence(Contract):
    evidence_id: str
    version: str  # 커밋 SHA. TIL처럼 SHA가 없으면 내용의 해시
    kind: EvidenceKind
    author_id: Optional[str]  # 누가 했는지 모르면 None
    title: str
    excerpt: str  # 인용을 확인할 원문
    location: str  # 파일과 줄, 문단 등
    url: Optional[str] = None


def hash_evidence(items: Iterable[Evidence]) -> str:
    """근거가 하나라도 추가·삭제·변경되면 달라지는 값. 순서는 상관없다.

    제출용 포트폴리오 문서(portfolio)는 근거가 아니라서 넣지 않는다. 그 문서만 바뀌면 재평가하지 않는다.
    본인 기록(til)은 근거라서 넣는다.
    """
    lines = sorted(f"{e.evidence_id}:{e.version}" for e in items if e.kind != EvidenceKind.PORTFOLIO)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


class Preparation(Contract):
    """사용자가 준비를 마친 requirement_id."""

    practice_done: list[str] = []  # 면접 연습
    document_done: list[str] = []  # 포트폴리오 문장, 제출 자료


class AgentState(TypedDict, total=False):
    # 시작할 때 서버가 채움
    run_id: str
    event: Event

    # 총괄 (함께)
    retry_count: int  # HOLD 뒤 근거가 바뀌어 실제로 다시 판단한 횟수. 최대 2 (#124)
    approval: Optional[Approval]

    # 공고 분석 (B)
    posting: Posting
    previous_posting: Optional[Posting]  # 처음 보는 공고면 None
    changed_requirement_ids: list[str]  # 이전 버전과 달라진 요건

    # 개인 경험 분석 (A)
    evidence: list[Evidence]
    preparation: Preparation

    # 적합도 검증 (A)
    matches: list[RequirementMatch]
    decision: Decision
    reason: str
    citations: list[Citation]
    ask_user: Optional[str]

    # 지원 전략 작성 (B)
    pack: Optional[PrepPack]
