"""사건: 공고가 바뀌었거나 작업물이 추가됐다고 알리는 입력.

정의하지 않은 항목이 들어오면 오류가 난다. 이름을 잘못 쓴 것을 바로 알기 위해서다.
"""
from enum import Enum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventType(str, Enum):
    POSTING_RECEIVED = "posting_received"  # 공고 등록·정정
    EVIDENCE_ADDED = "evidence_added"  # 작업물 추가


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
