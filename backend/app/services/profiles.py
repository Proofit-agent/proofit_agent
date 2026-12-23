"""사용자가 등록한 근거, 본인으로 고른 작성자, 준비 기록."""
import hashlib
from collections.abc import Iterable
from typing import Literal, Protocol

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel
from backend.app.services.preferences import Preferences

from contracts import Evidence, EvidenceKind, Preparation


MAX_DOCUMENT = 30_000  # 포트폴리오 문서로 모델에 넘기는 최대 글자 수
Picked = Literal["", "commit", "pull", "repo"]  # 사용자가 직접 고른 단위. 자동 확인은 빈 값이다


class Profile(BaseModel):
    preferences: Preferences | None = None
    evidence: list[Evidence] = []  # 팀원 커밋과 팀 문서도 들어 있다
    confirmed_author_ids: list[str] = []
    preparation: Preparation = Preparation()
    removed_repos: list[str] = []  # 연결을 해제한 저장소(소문자 owner/name). 자동 확인이 새 커밋을 넣지 않는다(#148)
    removed_commits: list[str] = []  # 사용자가 연결을 해제한 커밋 SHA. 자동 확인이나 저장소 재등록으로 되살리지 않는다(#148)


def materials(profile: Profile) -> list[Evidence]:
    """등록한 링크와 파일(kind=til). 예전에 따로 등록한 제출용 포트폴리오도 자료 하나로 본다."""
    return [e for e in profile.evidence if e.excerpt.strip() and (
        e.kind == EvidenceKind.PORTFOLIO or e.kind == EvidenceKind.TIL and e.author_id in profile.confirmed_author_ids)]


def portfolio_document(profile: Profile) -> Evidence | None:
    """추천과 제안이 읽는 포트폴리오 문서. 등록한 링크와 파일을 이어 붙여 만들고 저장하지 않는다.

    MAX_DOCUMENT를 넘으면 최근에 등록한 자료부터 담는다. 근거가 아니라서 성과를 증명하는 데 쓰지 않는다.
    """
    return joined_materials(profile)[0]


def joined_materials(profile: Profile) -> tuple[Evidence | None, set[str]]:
    """포트폴리오 문서와, 그 문서에 전문이 담긴 자료의 ID.

    길이 제한으로 빠지거나 일부만 담긴 자료는 ID에 넣지 않는다. 어느 줄에 적힌 경험인지 저장하지 않아
    남은 부분에 그 설명이 있는지 알 수 없다.
    """
    items = materials(profile)
    if not items:
        return None, set()
    if len(items) == 1 and items[0].kind == EvidenceKind.PORTFOLIO:
        return items[0], {items[0].evidence_id}
    texts, left, whole = [], MAX_DOCUMENT, set()
    for item in reversed(items):
        text = item.excerpt.strip()
        if len(text) <= left:
            whole.add(item.evidence_id)
        else:
            text = text[:left].rpartition("\n")[0].strip()  # 줄 중간에서 자르지 않는다
        if not text:
            break
        texts.append(text)
        left -= len(text) + 2
        if left <= 0:
            break
    body = "\n\n".join(reversed(texts)) or items[-1].excerpt.strip()[:MAX_DOCUMENT]
    # 예전 제출용 문서의 ID(portfolio)와 달라야 한다. 같으면 그 문서가 길이 제한으로 빠져도 여기 적힌 것으로 보인다
    return Evidence(evidence_id="materials", version=hashlib.sha256(body.encode()).hexdigest()[:16],
                    kind=EvidenceKind.PORTFOLIO, author_id=None, title="등록한 링크와 파일", excerpt=body,
                    location="등록한 링크와 파일"), whole


class Profiles(Protocol):
    def get(self, session_id: str, user_id: str) -> Profile:
        """없으면 빈 Profile. 다른 세션의 기록은 보이지 않아야 한다."""

    def add_evidence(self, session_id: str, user_id: str, items: Iterable[Evidence],
                     author_ids: Iterable[str] = (), picked: Picked = "",
                     repos: Iterable[str] = ()) -> list[str]:
        """새로 추가되거나 버전이 바뀐 근거의 ID만 돌려준다. 같은 근거를 다시 넣으면 빈 목록이다.

        author_ids는 사용자가 본인으로 고른 작성자다. 근거와 함께 저장해 둘 중 하나만 남지 않게 한다.
        연결을 해제한 커밋과 저장소는 넣지 않는다. picked는 사용자가 직접 고른 단위다. 커밋 링크(commit)와 저장소(repo)는
        해제 표시를 지우고, PR(pull)은 저장소 해제를 유지한 채 그 커밋만 넣는다. repos는 고른 저장소다.
        이미 저장했거나 오래돼 새로 받은 커밋이 없어도 그 저장소의 해제 표시를 지운다.
        """

    def remove_evidence(self, session_id: str, user_id: str, evidence_id: str | None = None, *,
                        repo: str | None = None, author_id: str | None = None) -> bool:
        """본인 근거 하나, 저장소 하나, 작성자 하나 중 고른 것의 연결을 해제한다. 해제할 것이 없으면 False다."""


class MemoryProfiles:
    """서버를 끄면 사라진다. DB를 연결하면 바꾼다."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Profile] = {}
        self.resumes = {}
        self.chats = {}

    def get(self, session_id: str, user_id: str) -> Profile:
        return self._items.get((session_id, user_id), Profile()).model_copy(deep=True)

    def put(self, session_id: str, user_id: str, profile: Profile) -> None:
        self._items[session_id, user_id] = profile.model_copy(deep=True)

    def add_evidence(self, session_id: str, user_id: str, items: Iterable[Evidence],
                     author_ids: Iterable[str] = (), picked: Picked = "",
                     repos: Iterable[str] = ()) -> list[str]:
        profile = self.get(session_id, user_id)
        new = _new(profile, _allowed(profile, items, picked, repos))
        profile.evidence = list(({e.evidence_id: e for e in profile.evidence} | new).values())
        profile.confirmed_author_ids = _confirmed(profile, author_ids)
        self.put(session_id, user_id, profile)
        return list(new)

    def remove_evidence(self, session_id: str, user_id: str, evidence_id: str | None = None, *,
                        repo: str | None = None, author_id: str | None = None) -> bool:
        profile = self.get(session_id, user_id)
        if not _remove(profile, evidence_id, repo, author_id):
            return False
        self.put(session_id, user_id, profile)
        return True

    def forget(self, session_id: str) -> None:
        """게스트 초기화. 그 세션의 모든 사용자 기록을 지운다."""
        self.resumes.pop(session_id, None)
        for key in [k for k in self.chats if k[0] == session_id]:
            del self.chats[key]
        self._items = {k: v for k, v in self._items.items() if k[0] != session_id}


def _confirmed(profile: Profile, author_ids: Iterable[str]) -> list[str]:
    return list(dict.fromkeys([*profile.confirmed_author_ids, *author_ids]))


def _repo(item: Evidence) -> str:
    return item.evidence_id.rpartition("@")[0]  # 커밋 근거 ID는 소문자 저장소@SHA다


def _allowed(profile: Profile, items: Iterable[Evidence], picked: Picked,
             repos: Iterable[str]) -> list[Evidence]:
    """저장 직전에 거른다. GitHub에서 받는 사이에 해제한 커밋도 다시 들어가지 않는다."""
    items = list(items)
    commits = [e for e in items if e.kind == EvidenceKind.COMMIT]
    if picked == "commit":
        again = {e.version for e in commits}
        profile.removed_commits = [sha for sha in profile.removed_commits if sha not in again]
    if picked == "repo":
        again = {_repo(e) for e in commits} | {repo.lower() for repo in repos}
        profile.removed_repos = [repo for repo in profile.removed_repos if repo not in again]
    return [e for e in items if e.kind != EvidenceKind.COMMIT or (
        e.version not in profile.removed_commits and (picked or _repo(e) not in profile.removed_repos))]


def _remove(profile: Profile, evidence_id: str | None, repo: str | None, author_id: str | None) -> bool:
    if sum(value is not None for value in (evidence_id, repo, author_id)) != 1:
        raise ValueError("해제할 작업물, 저장소, 계정 중 하나만 고릅니다.")
    repo = repo and repo.lower()

    def chosen(e: Evidence) -> bool:
        if e.kind == EvidenceKind.PORTFOLIO:  # 예전에 등록한 제출용 문서는 하나씩만 지운다
            return evidence_id is not None and e.evidence_id == evidence_id
        if e.kind not in (EvidenceKind.COMMIT, EvidenceKind.TIL) or e.author_id not in profile.confirmed_author_ids:
            return False
        if evidence_id is not None:
            return e.evidence_id == evidence_id
        return e.kind == EvidenceKind.COMMIT and (_repo(e) == repo if repo is not None else e.author_id == author_id)

    gone = [e for e in profile.evidence if chosen(e)]
    if not gone:
        return False
    ids = {e.evidence_id for e in gone}
    profile.evidence = [e for e in profile.evidence if e.evidence_id not in ids]
    if repo is not None and repo not in profile.removed_repos:
        profile.removed_repos.append(repo)
    if evidence_id is not None:  # 저장소·계정은 사용자가 다시 등록하면 커밋도 돌아와야 하므로 커밋마다 남기지 않는다
        profile.removed_commits += [e.version for e in gone if e.kind == EvidenceKind.COMMIT
                                    and e.version not in profile.removed_commits]
    return True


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
                     author_ids: Iterable[str] = (), picked: Picked = "",
                     repos: Iterable[str] = ()) -> list[str]:
        """같은 사용자의 두 요청이 겹쳐도 근거가 빠지지 않게 행을 잠그고 고친다."""
        items = list(items)
        with self._connections.connection() as conn, conn.transaction():
            conn.execute("insert into profiles (session_id, user_id, profile) values (%s, %s, %s) "
                         "on conflict (session_id, user_id) do nothing",
                         (session_id, user_id, Jsonb(Profile().model_dump(mode="json"))))
            row = conn.execute("select profile from profiles where session_id = %s and user_id = %s for update",
                               (session_id, user_id)).fetchone()
            profile = Profile.model_validate(row["profile"])
            removed = profile.removed_repos, profile.removed_commits
            new, confirmed = _new(profile, _allowed(profile, items, picked, repos)), _confirmed(profile, author_ids)
            if new or confirmed != profile.confirmed_author_ids or removed != (
                    profile.removed_repos, profile.removed_commits):
                profile.evidence = list(({e.evidence_id: e for e in profile.evidence} | new).values())
                profile.confirmed_author_ids = confirmed
                self._put(conn, session_id, user_id, profile)
                # 서버리스에서는 새 작업물과 재평가 예약이 함께 커밋되거나 함께 취소된다.
                if self.on_work and any(e.kind in (EvidenceKind.COMMIT, EvidenceKind.TIL) for e in new.values()):
                    self.on_work((session_id, user_id), conn)
        return list(new)

    def remove_evidence(self, session_id: str, user_id: str, evidence_id: str | None = None, *,
                        repo: str | None = None, author_id: str | None = None) -> bool:
        with self._connections.connection() as conn, conn.transaction():
            row = conn.execute("select profile from profiles where session_id = %s and user_id = %s for update",
                               (session_id, user_id)).fetchone()
            if not row or not _remove(profile := Profile.model_validate(row["profile"]), evidence_id, repo, author_id):
                return False
            self._put(conn, session_id, user_id, profile)
            if self.on_work:  # 해제와 재평가 예약도 함께 커밋한다
                self.on_work((session_id, user_id), conn)
        return True
