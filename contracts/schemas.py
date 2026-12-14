"""두 사람의 코드가 주고받는 데이터 모양. 설명과 담당은 README.md에 있다.

정의하지 않은 항목이 들어오면 오류가 난다. 이름을 잘못 쓴 것을 바로 알기 위해서다.
"""
import hashlib
from collections.abc import Iterable
from enum import Enum
from typing import Optional

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- 정해진 값 ----
class EventType(str, Enum):
    POSTING_RECEIVED = "posting_received"  # 공고 등록·정정
    EVIDENCE_ADDED = "evidence_added"  # 작업물 추가


class Decision(str, Enum):
    ACTION = "ACTION"
    SILENT = "SILENT"
    HOLD = "HOLD"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"  # 사용자가 취소
    INVALIDATED = "invalidated"  # 공고나 근거가 바뀌어 무효


class RequirementLevel(str, Enum):
    REQUIRED = "required"  # 필수
    PREFERRED = "preferred"  # 우대
    TECH = "tech"  # 사용 기술


class MatchStatus(str, Enum):
    CONFIRMED = "confirmed"  # 근거 있음
    PARTIAL = "partial"  # 일부만 확인
    SELF_REPORTED = "self_reported"  # 본인 진술
    UNVERIFIED = "unverified"  # 자료에서 미확인


class EvidenceKind(str, Enum):
    COMMIT = "commit"
    PR = "pr"
    TIL = "til"
    TEAM_DOC = "team_doc"


class SourceType(str, Enum):
    POSTING = "posting"
    EVIDENCE = "evidence"


# ---- 1. 사건 ----
class Event(Contract):
    """작업물 하나가 공고 여러 개와 관련되면 공고마다 사건을 하나씩 만든다."""

    event_id: str  # 같은 사건을 다시 보낼 때는 같은 값을 쓴다
    type: EventType
    session_id: str  # 브라우저별 구분. 화면이 보낸 값을 믿지 말고 서버가 쿠키로 채운다
    user_id: str
    posting_id: str
    posting_version: int = Field(ge=1)
    evidence_ids: list[str] = []  # 이번에 추가한 근거. posting_received면 비운다
    evidence_hash: str  # 사용자의 전체 근거로 hash_evidence()를 계산한 값
    received_at: AwareDatetime  # 시간대 필수. 예: 2026-12-16T10:00:00+09:00

    @model_validator(mode="after")
    def check(self):
        if (self.type == EventType.EVIDENCE_ADDED) != bool(self.evidence_ids):
            raise ValueError("evidence_ids는 evidence_added일 때만 채운다")
        return self


# ---- 공고와 근거 ----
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
    """근거가 하나라도 추가·삭제·변경되면 달라지는 값. 순서는 상관없다."""
    lines = sorted(f"{e.evidence_id}:{e.version}" for e in items)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


class Preparation(Contract):
    """사용자가 준비를 마친 requirement_id."""

    practice_done: list[str] = []  # 면접 연습
    document_done: list[str] = []  # 포트폴리오 문장, 제출 자료


# ---- 2. 응답 ----
class Citation(Contract):
    source_type: SourceType
    source_id: str  # posting_id 또는 evidence_id
    source_version: str  # 공고 버전("2") 또는 근거 버전(SHA)
    location: str
    quote: str  # 원문에 그대로 있는 문구


class AgentResponse(Contract):
    """에이전트를 한 번 실행한 결과. 채팅 화면과 검토 화면이 함께 읽는다."""

    run_id: str
    event_id: str
    decision: Decision
    reason: str  # 사용자에게 보여줄 수 있는 문장
    citations: list[Citation] = []
    pack_id: Optional[str] = None
    approval_status: Optional[ApprovalStatus] = None  # 승인받을 문장이 없으면 None
    ask_user: Optional[str] = None  # HOLD를 풀려면 필요한 자료나 질문

    @model_validator(mode="after")
    def check(self):
        if (self.decision == Decision.ACTION) != (self.pack_id is not None):
            raise ValueError("pack_id는 ACTION일 때만, 반드시 채운다")
        if self.decision == Decision.ACTION and not self.citations:
            raise ValueError("ACTION에는 인용이 필요하다")
        if self.decision != Decision.ACTION and self.approval_status:
            raise ValueError("approval_status는 ACTION일 때만 채운다")
        if (self.decision == Decision.HOLD) != bool(self.ask_user):
            raise ValueError("ask_user는 HOLD일 때만, 반드시 채운다")
        return self


# ---- 면접 대비 팩 ----
class RequirementMatch(Contract):
    requirement_id: str
    status: MatchStatus
    evidence_ids: list[str] = []
    note: str = ""


class PortfolioSentence(Contract):
    before: str
    after: str
    evidence_ids: list[str] = Field(min_length=1)


class Question(Contract):
    question_id: str
    text: str
    evidence_ids: list[str] = []


class PrepPack(Contract):
    pack_id: str
    posting_id: str
    posting_version: int = Field(ge=1)
    matches: list[RequirementMatch]
    sentence: Optional[PortfolioSentence] = None  # 문서 준비가 끝났으면 None
    questions: list[Question] = []  # 3개. 면접 연습이 끝났으면 0개
    gap: Optional[str] = None  # 보완점 1개

    @model_validator(mode="after")
    def check(self):
        if len(self.questions) not in (0, 3):
            raise ValueError("질문은 3개이거나 없어야 한다")
        if not self.sentence and not self.questions:
            raise ValueError("문장과 질문이 모두 없으면 팩을 만들지 않는다")
        return self


# ---- 승인 ----
class Approval(Contract):
    approval_id: str  # 중복 클릭을 막는 고유 키
    pack_id: str
    posting_version: int = Field(ge=1)
    document_hash: str  # 승인받을 문장의 해시. 문장을 고치면 새 승인을 만든다
    status: ApprovalStatus


class ApprovalRequest(Contract):
    """사용자가 승인·거절 버튼을 눌렀을 때 화면이 보내는 값."""

    approval_id: str
    document_hash: str  # 사용자가 화면에서 본 문장의 해시
    approve: bool
