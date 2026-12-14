"""LangGraph 단계 사이에 넘기는 공통 상태.

각 값은 담당 쪽 단계만 채우고 상대방은 읽기만 한다. 단계는 바뀐 값만 반환한다.
"""
from enum import Enum
from typing import Optional, TypedDict

from . import schemas
from .schemas import (Approval, Citation, Decision, Event, Evidence, Posting, Preparation, PrepPack,
                      RequirementMatch)


class AgentState(TypedDict, total=False):
    # 시작할 때 서버가 채움
    run_id: str
    event: Event

    # B: 공고와 승인
    posting: Posting
    previous_posting: Optional[Posting]  # 처음 보는 공고면 None
    changed_requirement_ids: list[str]  # 이전 버전과 달라진 요건
    pack: Optional[PrepPack]
    approval: Optional[Approval]

    # A: 경험과 판단
    evidence: list[Evidence]
    preparation: Preparation
    matches: list[RequirementMatch]
    retry_count: int  # 재검색 횟수. 최대 2
    decision: Decision
    reason: str
    citations: list[Citation]
    ask_user: Optional[str]


# 저장한 상태를 다시 읽을 때 LangGraph가 허용할 형식 목록
CHECKPOINT_TYPES = [(schemas.__name__, name) for name, t in vars(schemas).items()
                    if isinstance(t, type) and t.__module__ == schemas.__name__
                    and issubclass(t, (schemas.Contract, Enum))]
