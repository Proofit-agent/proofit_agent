"""응답: 에이전트의 판단, 면접 대비 팩, 승인."""
from enum import Enum
from typing import Optional

from pydantic import Field, model_validator

from .event import Contract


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


class MatchStatus(str, Enum):
    CONFIRMED = "confirmed"  # 근거 있음
    PARTIAL = "partial"  # 일부만 확인
    SELF_REPORTED = "self_reported"  # 본인 진술
    UNVERIFIED = "unverified"  # 자료에서 미확인


class SourceType(str, Enum):
    POSTING = "posting"
    EVIDENCE = "evidence"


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


class RequirementMatch(Contract):
    requirement_id: str
    status: MatchStatus
    evidence_ids: list[str] = []
    note: str = ""
    # 이 요건의 경험이 이미 적혀 있는 정리 문서(kind=portfolio)의 evidence_id.
    # 근거는 확인됐는데 비어 있으면 "정리되지 않은 경험"이다
    documented_ids: list[str] = []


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
    gap: Optional[str] = None  # 보완점 1개. 근거가 없는 요건에 새로 만들 작업물을 제안한다
    gap_requirement_id: Optional[str] = None  # 보완점이 가리키는 요건. matches에 있어야 하고, 화면이 공고 원문과 함께 보여준다

    @model_validator(mode="after")
    def check(self):
        if self.gap_requirement_id and not self.gap:
            raise ValueError("gap_requirement_id는 gap이 있을 때만 채운다")
        if self.gap_requirement_id and self.gap_requirement_id not in {m.requirement_id for m in self.matches}:
            raise ValueError("gap_requirement_id는 같은 팩의 matches에 있는 요건이어야 한다")
        if len(self.questions) not in (0, 3):
            raise ValueError("질문은 3개이거나 없어야 한다")
        if not self.sentence and not self.questions:
            raise ValueError("문장과 질문이 모두 없으면 팩을 만들지 않는다")
        return self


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
