"""사용자가 등록한 근거, 본인으로 고른 작성자, 준비 기록."""
from collections.abc import Iterable
from typing import Protocol

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel
from backend.app.services.preferences import Preferences

from contracts import Evidence, EvidenceKind, Preparation


class Profile(BaseModel):
    preferences: Preferences | None = None
    evidence: list[Evidence] = []  # 팀원 커밋과 팀 문서도 들어 있다
    confirmed_author_ids: list[str] = []
    preparation: Preparation = Preparation()


class Profiles(Protocol):
    def get(self, session_id: str, user_id: str) -> Profile:
        """없으면 빈 Profile. 다른 세션의 기록은 보이지 않아야 한다."""

    def add_evidence(self, session_id: str, user_id: str, items: Iterable[Evidence],
                     author_ids: Iterable[str] = ()) -> list[str]:
        """새로 추가되거나 버전이 바뀐 근거의 ID만 돌려준다. 같은 근거를 다시 넣으면 빈 목록이다.

        author_ids는 사용자가 본인으로 고른 작성자다. 근거와 함께 저장해 둘 중 하나만 남지 않게 한다.
        """


class MemoryProfiles:
    """서버를 끄면 사라진다. DB를 연결하면 바꾼다."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Profile] = {}
        self.resumes = {}

    def get(self, session_id: str, user_id: str) -> Profile:
        return self._items.get((session_id, user_id), Profile()).model_copy(deep=True)

    def put(self, session_id: str, user_id: str, profile: Profile) -> None:
        self._items[session_id, user_id] = profile.model_copy(deep=True)

    def add_evidence(self, session_id: str, user_id: str, items: Iterable[Evidence],
                     author_ids: Iterable[str] = ()) -> list[str]:
        profile = self.get(session_id, user_id)
        saved = {e.evidence_id: e for e in profile.evidence}
        new = {e.evidence_id: e for e in items if e.evidence_id not in saved or saved[e.evidence_id].version != e.version}
        profile.evidence = list((saved | new).values())
        profile.confirmed_author_ids = _confirmed(profile, author_ids)
        self.put(session_id, user_id, profile)
        return list(new)

    def forget(self, session_id: str) -> None:
        """게스트 초기화. 그 세션의 모든 사용자 기록을 지운다."""
        self.resumes.pop(session_id, None)
        self._items = {k: v for k, v in self._items.items() if k[0] != session_id}


def _confirmed(profile: Profile, author_ids: Iterable[str]) -> list[str]:
    return list(dict.fromkeys([*profile.confirmed_author_ids, *author_ids]))


def _new(profile: Profile, items: Iterable[Evidence]) -> dict[str, Evidence]:
    saved = {e.evidence_id: e for e in profile.evidence}
    return {e.evidence_id: e for e in items if e.evidence_id not in saved or saved[e.evidence_id].version != e.version}


class PostgresProfiles:
    """proofit_private.profiles. 세션과 사용자마다 한 행. 서버를 다시 켜도 남는다."""

    def __init__(self, connections: ConnectionPool) -> None:
        self._connections = connections
        self.on_work = None

    def get(self, session_id: str, user_id: str) -> Profile:
        with self._connections.connection() as conn:
            row = conn.execute("select profile from profiles where session_id = %s and user_id = %s",
                               (session_id, user_id)).fetchone()
        return Profile.model_validate(row["profile"]) if row else Profile()

    def put(self, session_id: str, user_id: str, profile: Profile) -> None:
        """통째로 바꾼다. 근거를 더할 때는 add_evidence를 쓴다. 겹치는 요청이 더한 근거를 덮어쓸 수 있다."""
        with self._connections.connection() as conn:
            self._put(conn, session_id, user_id, profile)

    @staticmethod
    def _put(conn, session_id: str, user_id: str, profile: Profile) -> None:
        conn.execute("insert into profiles (session_id, user_id, profile) values (%s, %s, %s) "
                     "on conflict (session_id, user_id) do update set profile = excluded.profile, updated_at = now()",
                     (session_id, user_id, Jsonb(profile.model_dump(mode="json"))))

    def add_evidence(self, session_id: str, user_id: str, items: Iterable[Evidence],
                     author_ids: Iterable[str] = ()) -> list[str]:
        """같은 사용자의 두 요청이 겹쳐도 근거가 빠지지 않게 행을 잠그고 고친다."""
        items = list(items)
        with self._connections.connection() as conn, conn.transaction():
            conn.execute("insert into profiles (session_id, user_id, profile) values (%s, %s, %s) "
                         "on conflict (session_id, user_id) do nothing",
                         (session_id, user_id, Jsonb(Profile().model_dump(mode="json"))))
            row = conn.execute("select profile from profiles where session_id = %s and user_id = %s for update",
                               (session_id, user_id)).fetchone()
            profile = Profile.model_validate(row["profile"])
            new, confirmed = _new(profile, items), _confirmed(profile, author_ids)
            if new or confirmed != profile.confirmed_author_ids:
                profile.evidence = list(({e.evidence_id: e for e in profile.evidence} | new).values())
                profile.confirmed_author_ids = confirmed
                self._put(conn, session_id, user_id, profile)
                # 서버리스에서는 새 작업물과 재평가 예약이 함께 커밋되거나 함께 취소된다.
                if self.on_work and any(e.kind in (EvidenceKind.COMMIT, EvidenceKind.TIL) for e in new.values()):
                    self.on_work((session_id, user_id), conn)
        return list(new)
