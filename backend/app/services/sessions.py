"""게스트 세션. 서버가 발급한 무작위 ID만 쿠키로 주고, 화면이 보낸 session_id는 믿지 않는다.

- 발급: 추측할 수 없는 ID를 만들고 만료 시각과 함께 저장한다
- 확인: 저장돼 있고 만료되지 않았으면 유효하다. 초기화한 세션은 저장소에 없으므로 무효다
- 초기화: 그 세션의 대화, 모의 지원함, 근거, 세션 행을 지운다
"""
import hashlib
import secrets
from uuid import UUID
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Protocol

from langgraph.checkpoint.memory import InMemorySaver
from psycopg_pool import ConnectionPool

from backend.app import db
from backend.app.services.outbox import MemoryOutbox
from backend.app.services.profiles import MemoryProfiles

SESSION_TTL = timedelta(days=7)  # 쿠키와 저장소 행이 함께 끝난다


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_session_id() -> str:
    return secrets.token_urlsafe(32)


class Sessions(Protocol):
    ttl: timedelta

    def create(self) -> str:
        """새 세션 ID를 저장하고 돌려준다."""

    def valid(self, session_id: str) -> bool:
        """저장돼 있고 만료되지 않았으면 True."""

    def delete(self, session_id: str) -> None:
        """그 세션의 모든 기록을 지운다. 없는 세션이면 아무 일도 하지 않는다."""


class MemorySessions:
    """서버를 끄면 사라진다. 로컬 개발과 테스트용이다. 저장소도 모두 메모리여야 초기화할 수 있다.

    lock은 메모리 총괄(api._Serial)과 함께 쓴다. 초기화는 처리 중인 요청이 끝난 뒤에 하고,
    요청은 lock을 쥔 뒤 세션이 아직 유효한지 다시 본다.
    """

    def __init__(self, outbox: MemoryOutbox, profiles: MemoryProfiles, checkpointer: InMemorySaver,
                 ttl: timedelta = SESSION_TTL, now: Callable[[], datetime] = _now) -> None:
        self.ttl, self._now = ttl, now
        self._outbox, self._profiles, self._checkpointer = outbox, profiles, checkpointer
        self._expires: dict[str, datetime] = {}
        self.lock = threading.RLock()

    def create(self) -> str:
        session_id = new_session_id()
        with self.lock:
            self._expires[session_id] = self._now() + self.ttl
        return session_id

    def valid(self, session_id: str) -> bool:
        expires = self._expires.get(session_id)
        return expires is not None and expires > self._now()

    def delete(self, session_id: str) -> None:
        prefix = db.thread_prefix(session_id)
        with self.lock:
            for thread in [t for t in list(self._checkpointer.storage) if t.startswith(prefix)]:
                self._checkpointer.delete_thread(thread)
            self._outbox.forget(session_id)
            self._profiles.forget(session_id)
            self._expires.pop(session_id, None)


class PostgresSessions:
    """proofit_private.sessions. 초기화는 db.delete_session으로 처리 중인 요청이 끝나기를 기다린 뒤 지운다."""

    def __init__(self, connections: ConnectionPool, locks: ConnectionPool, ttl: timedelta = SESSION_TTL) -> None:
        self.ttl, self._connections, self._locks = ttl, connections, locks

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def sign_in(self, account: UUID, label: str, previous: str | None) -> str:
        # Supabase가 확인한 계정에만 고정 저장 공간을 배정한다. 이 ID 자체는 인증 수단이 아니다.
        workspace, token = "member:" + str(account), new_session_id()
        with self._connections.connection() as conn, conn.transaction():
            conn.execute("""insert into sessions (session_id, expires_at) values (%s, now()+%s)
                            on conflict (session_id) do update
                            set expires_at=greatest(sessions.expires_at, excluded.expires_at)""",
                         (workspace, self.ttl))
            # 이 브라우저의 이전 로그인과, 로그아웃 없이 만료된 모든 기기의 로그인을 지운다
            conn.execute("delete from account_logins where token_hash=%s or expires_at<=now()",
                         (self._digest(previous or ""),))
            conn.execute("insert into account_logins(token_hash,session_id,label,expires_at) values (%s,%s,%s,now()+%s)",
                         (self._digest(token), workspace, label, self.ttl))
        return token

    def login(self, token: str) -> dict | None:
        with self._connections.connection() as conn:
            return conn.execute("""select session_id,label from account_logins join sessions using(session_id)
                                   where token_hash=%s and account_logins.expires_at>now() and sessions.expires_at>now()""",
                                (self._digest(token),)).fetchone()

    def sign_out(self, token: str) -> None:
        with self._connections.connection() as conn:
            conn.execute("delete from account_logins where token_hash=%s", (self._digest(token),))

    def create(self) -> str:
        session_id = new_session_id()
        with self._connections.connection() as conn:
            conn.execute(f"insert into {db.SCHEMA}.sessions (session_id, expires_at) values (%s, now() + %s)",
                         (session_id, self.ttl))
        return session_id

    def valid(self, session_id: str) -> bool:
        with self._connections.connection() as conn:
            row = conn.execute(f"select 1 from {db.SCHEMA}.sessions where session_id = %s and expires_at > now()",
                               (session_id,)).fetchone()
        return row is not None

    def delete(self, session_id: str) -> None:
        db.delete_session(self._connections, self._locks, session_id)
