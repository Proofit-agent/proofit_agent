"""Supabase PostgreSQL 연결. 서버만 DATABASE_URL로 접속하고, 상태는 proofit_private 스키마에 둔다.

- pool(): 연결 묶음. 연결마다 search_path를 proofit_private로 맞춘다. LangGraph 체크포인터가 테이블 이름을
  스키마 없이 쓰기 때문이다. Supabase 풀러에서도 쓰도록 미리 준비한 문장(prepared statement)은 쓰지 않는다.
  우리 테이블은 스키마를 붙여 쓴다. 체크포인터는 search_path가 연결에 남아야 하므로 DATABASE_URL은 직접 연결이나
  세션 풀러(5432)여야 하고, 트랜잭션 풀러(6543)는 쓰지 않는다
- checkpointer(): LangGraph 체크포인트 저장소. 테이블은 supabase/migrations가 만든다
- LockedOrchestrator: 대화(세션·사용자·공고) 하나에 요청 하나씩. 다른 서버 프로세스와도 advisory lock으로 나눈다.
  잠금은 작업용과 다른 연결 묶음(locks)에서 쥔다. 잠금을 기다리는 요청이 작업용 연결을 다 쥐면
  잠금을 쥔 요청이 체크포인트를 저장하지 못하고 멈춘다(#50 리뷰)
- delete_session(): 게스트 초기화 때 그 세션의 체크포인트, 모의 지원함, 근거를 지운다. 처리 중인 요청이 끝나기를
  기다린 뒤 지우므로, 지운 뒤에 그 요청이 체크포인트를 다시 쓰지 않는다

테이블은 supabase/migrations/20261215120000_session_state.sql에 있다.
"""
import json
import os
from datetime import timedelta
from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import Connection, errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from backend.app.graph.orchestrator import GraphState, Orchestrator
from contracts import CHECKPOINT_TYPES, AgentResponse, Approval, ApprovalRequest, Event

SCHEMA = "proofit_private"
# 붐빌 때 늘린 연결을 쉬는 채로 쥐고 있는 시간(초). 이만큼 지날 때마다 하나씩 닫는다. 기본값 600이면 5개를 1개로
# 줄이는 데 40분이 걸려, 그동안 다른 인스턴스와 재평가가 새 연결을 얻지 못한다(#192)
MAX_IDLE = 60
LOCK_WAIT = timedelta(minutes=2)  # 같은 대화의 앞 요청을 기다리는 최대 시간. 모델 호출 몇 번이 들어간다
LOCK_HOLD = timedelta(minutes=10)  # 잠금을 쥔 채 쉬는 트랜잭션을 DB가 끊지 않게 하는 시간


class ConversationBusy(Exception):
    """같은 대화의 앞 요청이 LOCK_WAIT 안에 끝나지 않았다. 화면은 잠시 후 다시 보내라고 안내한다."""


class SessionGone(Exception):
    """잠금을 기다리는 사이 세션이 초기화되거나 만료됐다. 지운 세션에 대화를 다시 쓰지 않으려고 멈춘다."""


def _configure(conn: Connection) -> None:
    conn.execute(f"set search_path to {SCHEMA}")


def pool(url: str | None = None, max_size: int = 10) -> ConnectionPool:
    """url이 없으면 DATABASE_URL. 다 쓰면 close()한다. 작업용과 잠금용(LockedOrchestrator)을 따로 만든다."""
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL에 Supabase PostgreSQL 연결 주소를 설정하세요.")
    return ConnectionPool(url, min_size=1, max_size=max_size, max_idle=MAX_IDLE, configure=_configure, open=True,
                          kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row,
                                  "connect_timeout": 10})


def checkpointer(connections: ConnectionPool) -> PostgresSaver:
    """테이블은 마이그레이션이 만든다. setup()은 패키지 새 버전이 더한 단계만 실행한다."""
    saver = PostgresSaver(connections, serde=JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES))
    saver.setup()
    return saver


def thread_id(session_id: str, user_id: str, posting_id: str) -> str:
    """Orchestrator가 쓰는 대화 ID와 같다."""
    return Orchestrator._config(session_id, user_id, posting_id)["configurable"]["thread_id"]


@contextmanager
def _locked(locks: ConnectionPool, session_id: str, conversation: str | None, check_session: bool = False,
            wait: timedelta | None = None) -> Iterator[None]:
    """세션 잠금과 대화 잠금을 쥔다. 트랜잭션이 끝나면 풀린다.

    conversation이 있으면 요청이다. 세션 잠금을 함께(shared) 쥐고 그 대화만 혼자 쥔다.
    conversation이 None이면 세션 초기화다. 세션 잠금을 혼자 쥐어 그 세션의 요청이 모두 끝나기를 기다린다.
    세션 단위 잠금(pg_advisory_lock) 대신 트랜잭션 잠금을 쓴다. 풀러가 연결을 바꿔 줘도 잠금이 남지 않는다.
    check_session이면 잠금을 쥔 뒤 세션이 아직 있는지 본다. 초기화가 끝나기를 기다린 요청이 지운 세션에 다시 쓰지 않게 한다.
    """
    with locks.connection() as conn:
        try:
            with conn.transaction():
                conn.execute("select set_config('lock_timeout', %s, true), "
                             "set_config('idle_in_transaction_session_timeout', %s, true)",
                             (f"{int((wait or LOCK_WAIT).total_seconds() * 1000)}ms", f"{int(LOCK_HOLD.total_seconds() * 1000)}ms"))
                session = json.dumps(["session", session_id])
                if conversation is None:
                    conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (session,))
                else:
                    conn.execute("select pg_advisory_xact_lock_shared(hashtextextended(%s, 0)), "
                                 "pg_advisory_xact_lock(hashtextextended(%s, 0))", (session, conversation))
                    if check_session and conn.execute(f"select 1 from {SCHEMA}.sessions where session_id = %s and "
                                                      "expires_at > now()", (session_id,)).fetchone() is None:
                        raise SessionGone("세션이 초기화됐거나 끝났어요.")
                yield
        except errors.LockNotAvailable as error:
            raise ConversationBusy("같은 대화의 앞 요청이 아직 처리 중이에요.") from error


class LockedOrchestrator:
    """Orchestrator를 감싸 같은 대화의 사건과 승인을 하나씩 처리한다.

    Orchestrator._restore는 요청을 하나씩 처리한다고 가정한다. 같은 대화의 두 요청이 겹치면 되돌리면서
    다른 요청의 결과를 지울 수 있다. 서버는 Orchestrator 대신 이것을 쓴다.
    locks는 Orchestrator의 저장소와 다른 연결 묶음이다. 그 크기가 동시에 처리하는 요청 수의 상한이 된다.
    check_session이면 잠금을 쥔 뒤 sessions 테이블에 유효한 세션이 있어야 처리한다(API 서버는 켠다).
    """

    def __init__(self, orchestrator: Orchestrator, locks: ConnectionPool, check_session: bool = False) -> None:
        self._inner, self._locks, self._check = orchestrator, locks, check_session

    def handle(self, event: Event) -> AgentResponse:
        with _locked(self._locks, event.session_id, thread_id(event.session_id, event.user_id, event.posting_id),
                     self._check):
            return self._inner.handle(event)

    def answer(self, session_id: str, user_id: str, posting_id: str, request: ApprovalRequest) -> Approval:
        with _locked(self._locks, session_id, thread_id(session_id, user_id, posting_id), self._check):
            return self._inner.answer(session_id, user_id, posting_id, request)

    def state(self, session_id: str, user_id: str, posting_id: str) -> GraphState | None:
        return self._inner.state(session_id, user_id, posting_id)


def thread_prefix(session_id: str) -> str:
    """그 세션의 모든 대화 ID가 이 문자열로 시작한다. thread_id는 ["세션", "사용자", "공고"]의 JSON이다."""
    return json.dumps([session_id])[:-1] + ", "


def delete_session(connections: ConnectionPool, locks: ConnectionPool, session_id: str) -> None:
    """게스트 초기화. 그 세션의 요청이 끝나기를 기다린 뒤 모든 대화, 모의 지원함, 근거, 세션 행을 한 번에 지운다."""
    prefix = thread_prefix(session_id)
    with _locked(locks, session_id, None), connections.connection() as conn, conn.transaction():
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            conn.execute(f"delete from {table} where left(thread_id, %s) = %s", (len(prefix), prefix))
        for table in ("submissions", "profiles", "sessions"):
            conn.execute(f"delete from {SCHEMA}.{table} where session_id = %s", (session_id,))
