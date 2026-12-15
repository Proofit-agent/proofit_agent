"""응답: 에이전트의 판단, 면접 대비 팩, 승인, 포트폴리오 제안."""
import hashlib
import json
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


class SuggestionKind(str, Enum):
    """포트폴리오 제안의 종류. 기획서 "작업물 전체를 종합한 포트폴리오 제안"의 표와 같다."""

    LEAD = "lead"  # 앞세울 작업물: 이 공고의 요건을 가장 잘 증명하는 본인 작업
    UNDOCUMENTED = "undocumented"  # 정리되지 않은 경험: 근거는 있는데 정리 문서 어디에도 없음
    EMPHASIZE = "emphasize"  # 강조: 본인이 맡은 일이 설명에 드러나게
    TRIM = "trim"  # 줄일 것: 붙여넣은 제출용 문서에서 공고와 관계없이 큰 항목
    NEW_WORK = "new_work"  # 새 작업물: 근거가 없는 요건을 증명할 작업


def suggestion_id(kind: SuggestionKind, requirement_ids: list[str], evidence_ids: list[str],
                  document_location: Optional[str] = None) -> str:
    """같은 대상을 가리키는 제안이면 같은 ID. 공고 버전과 문구는 넣지 않아 거절한 제안을 다시 알아본다."""
    key = json.dumps([SuggestionKind(kind).value, sorted(requirement_ids), sorted(evidence_ids), document_location],
                     ensure_ascii=False)
    return "sg-" + hashlib.sha256(key.encode()).hexdigest()[:12]


class PortfolioSuggestion(Contract):
    """제안 하나. 사용자가 받아들일지 고른다."""

    suggestion_id: str  # suggestion_id()로 만든다
    kind: SuggestionKind
    text: str = Field(min_length=1)  # 화면에 보이는 제안
    requirement_ids: list[str] = []  # 인용하는 공고 요건. 줄일 것만 비어 있을 수 있다
    evidence_ids: list[str] = []  # 인용하는 본인 근거. 새 작업물과 줄일 것은 비어 있다
    document_location: Optional[str] = None  # 붙여넣은 문서에서 가리키는 곳. 줄일 것은 필수

    @model_validator(mode="after")
    def check(self):
        if self.suggestion_id != suggestion_id(self.kind, self.requirement_ids, self.evidence_ids,
                                               self.document_location):
            raise ValueError("suggestion_id는 suggestion_id()로 만든다")
        uses_evidence = self.kind in (SuggestionKind.LEAD, SuggestionKind.UNDOCUMENTED, SuggestionKind.EMPHASIZE)
        if uses_evidence != bool(self.evidence_ids):
            raise ValueError("앞세울 작업물, 정리되지 않은 경험, 강조만 본인 근거를 인용하고, 반드시 인용한다")
        if self.kind != SuggestionKind.TRIM and not self.requirement_ids:
            raise ValueError("줄일 것 말고는 공고 요건을 인용한다")
        if self.kind == SuggestionKind.TRIM and not self.document_location:
            raise ValueError("줄일 것은 붙여넣은 문서의 위치를 가리킨다")
        return self


class PortfolioReview(Contract):
    """공고 한 건에 대한 포트폴리오 제안 묶음. matches는 적합도 검증 결과이고, 제안은 이것만 근거로 쓴다."""

    review_id: str
    posting_id: str
    posting_version: int = Field(ge=1)
    document_id: Optional[str] = None  # 붙여넣은 제출용 문서(kind=portfolio)의 evidence_id. 없으면 None
    matches: list[RequirementMatch]
    suggestions: list[PortfolioSuggestion] = []

    @model_validator(mode="after")
    def check(self):
        matches = {m.requirement_id: m for m in self.matches}
        ids = [s.suggestion_id for s in self.suggestions]
        if len(ids) != len(set(ids)):
            raise ValueError("같은 제안을 두 번 내지 않는다")
        for s in self.suggestions:
            if unknown := set(s.requirement_ids) - matches.keys():
                raise ValueError(f"제안이 matches에 없는 요건을 가리킨다: {sorted(unknown)}")
            cited = [matches[i] for i in s.requirement_ids]
            if s.kind == SuggestionKind.NEW_WORK:
                if any(m.status != MatchStatus.UNVERIFIED for m in cited):
                    raise ValueError("새 작업물은 근거가 확인되지 않은 요건만 가리킨다")
            elif s.kind != SuggestionKind.TRIM:
                confirmed = {i for m in cited if m.status != MatchStatus.UNVERIFIED for i in m.evidence_ids}
                if set(s.evidence_ids) - confirmed:
                    raise ValueError("제안은 가리키는 요건의 확인된 본인 근거만 인용한다")
            if s.kind == SuggestionKind.UNDOCUMENTED and any(m.documented_ids for m in cited):
                raise ValueError("정리되지 않은 경험은 정리 문서에 없는 요건만 가리킨다")
            if s.kind == SuggestionKind.TRIM and not self.document_id:
                raise ValueError("줄일 것은 제출용 문서를 붙여넣었을 때만 낸다")
        return self


class ApprovalRequest(Contract):
    """사용자가 승인·거절 버튼을 눌렀을 때 화면이 보내는 값."""

    approval_id: str
    document_hash: str  # 사용자가 화면에서 본 문장의 해시
    approve: bool
