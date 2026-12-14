"""사용자가 등록한 근거, 본인으로 고른 작성자, 준비 기록."""
from collections.abc import Iterable
from typing import Protocol

from pydantic import BaseModel

from contracts import Evidence, Preparation


class Profile(BaseModel):
    evidence: list[Evidence] = []  # 팀원 커밋과 팀 문서도 들어 있다
    confirmed_author_ids: list[str] = []
    preparation: Preparation = Preparation()


class Profiles(Protocol):
    def get(self, session_id: str, user_id: str) -> Profile:
        """없으면 빈 Profile. 다른 세션의 기록은 보이지 않아야 한다."""

    def add_evidence(self, session_id: str, user_id: str, items: Iterable[Evidence]) -> list[str]:
        """새로 추가되거나 버전이 바뀐 근거의 ID만 돌려준다. 같은 근거를 다시 넣으면 빈 목록이다."""


class MemoryProfiles:
    """서버를 끄면 사라진다. DB를 연결하면 바꾼다."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Profile] = {}

    def get(self, session_id: str, user_id: str) -> Profile:
        return self._items.get((session_id, user_id), Profile()).model_copy(deep=True)

    def put(self, session_id: str, user_id: str, profile: Profile) -> None:
        self._items[session_id, user_id] = profile.model_copy(deep=True)

    def add_evidence(self, session_id: str, user_id: str, items: Iterable[Evidence]) -> list[str]:
        profile = self.get(session_id, user_id)
        saved = {e.evidence_id: e for e in profile.evidence}
        new = {e.evidence_id: e for e in items if e.evidence_id not in saved or saved[e.evidence_id].version != e.version}
        profile.evidence = list((saved | new).values())
        self.put(session_id, user_id, profile)
        return list(new)
