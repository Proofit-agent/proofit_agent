"""Supabase PostgreSQL 연결. 서버만 DATABASE_URL로 접속하고, 상태는 proofit_private 스키마에 둔다.

- pool(): 연결 묶음. 연결마다 search_path를 proofit_private로 맞춘다. LangGraph 체크포인터가 테이블 이름을
  스키마 없이 쓰기 때문이다. Supabase 풀러에서도 쓰도록 미리 준비한 문장(prepared statement)은 쓰지 않는다
- checkpointer(): LangGraph 체크포인트 저장소. 테이블은 supabase/migrations가 만든다
- LockedOrchestrator: 대화(세션·사용자·공고) 하나에 요청 하나씩. 다른 서버 프로세스와도 advisory lock으로 나눈다
- delete_session(): 게스트 초기화 때 그 세션의 체크포인트, 모의 지원함, 근거를 지운다

테이블은 supabase/migrations/20261215120000_session_state.sql에 있다.
"""
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from backend.app.graph.orchestrator import GraphState, Orchestrator
from contracts import CHECKPOINT_TYPES, AgentResponse, Approval, ApprovalRequest, Event

SCHEMA = "proofit_private"


def _configure(conn: Connection) -> None:
    conn.execute(f"set search_path to {SCHEMA}")


def pool(url: str | None = None, max_size: int = 10) -> ConnectionPool:
    """url이 없으면 DATABASE_URL. 다 쓰면 close()한다."""
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL에 Supabase PostgreSQL 연결 주소를 설정하세요.")
    return ConnectionPool(url, min_size=1, max_size=max_size, configure=_configure, open=True,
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
def _conversation(connections: ConnectionPool, key: str) -> Iterator[None]:
    """같은 key의 다른 요청이 끝날 때까지 기다린다. 트랜잭션이 끝나면 잠금도 풀린다.

    세션 단위 잠금(pg_advisory_lock) 대신 트랜잭션 잠금을 쓴다. 풀러가 연결을 바꿔 줘도 잠금이 남지 않는다.
    잠금을 쥔 연결 하나는 요청이 끝날 때까지 묶이므로, 동시에 처리할 대화 수보다 연결 묶음이 커야 한다.
    """
    with connections.connection() as conn, conn.transaction():
        conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
        yield


class LockedOrchestrator:
    """Orchestrator를 감싸 같은 대화의 사건과 승인을 하나씩 처리한다.

    Orchestrator._restore는 요청을 하나씩 처리한다고 가정한다. 같은 대화의 두 요청이 겹치면 되돌리면서
    다른 요청의 결과를 지울 수 있다. 서버는 Orchestrator 대신 이것을 쓴다.
    """

    def __init__(self, orchestrator: Orchestrator, connections: ConnectionPool) -> None:
        self._inner, self._connections = orchestrator, connections

    def handle(self, event: Event) -> AgentResponse:
        with _conversation(self._connections, thread_id(event.session_id, event.user_id, event.posting_id)):
            return self._inner.handle(event)

    def answer(self, session_id: str, user_id: str, posting_id: str, request: ApprovalRequest) -> Approval:
        with _conversation(self._connections, thread_id(session_id, user_id, posting_id)):
            return self._inner.answer(session_id, user_id, posting_id, request)

    def state(self, session_id: str, user_id: str, posting_id: str) -> GraphState | None:
        return self._inner.state(session_id, user_id, posting_id)


def delete_session(connections: ConnectionPool, session_id: str) -> None:
    """게스트 초기화. 이 세션의 모든 대화, 모의 지원함, 근거, 세션 행을 한 트랜잭션으로 지운다."""
    prefix = json.dumps([session_id])[:-1] + ", "  # thread_id는 ["세션", "사용자", "공고"]의 JSON이다
    with connections.connection() as conn, conn.transaction():
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            conn.execute(f"delete from {table} where left(thread_id, %s) = %s", (len(prefix), prefix))
        for table in ("submissions", "profiles", "sessions"):
            conn.execute(f"delete from {table} where session_id = %s", (session_id,))
