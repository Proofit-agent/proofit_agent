"""세션·사용자별 공고. 총괄이 처리를 마친 체크포인트가 저장본이다.

붙여넣은 공고는 receive_text, 서버가 추출한 Posting(예: sync_posting 결과)은 receive로 받는다.
작업물 등록 뒤 reassess(session_id, user_id, works, added)를 호출한다.
API와 같은 세션 저장소, 체크포인터, PostgreSQL 잠금 풀을 공유한다.
"""
import json
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool

from backend.app import db
from backend.app.agents.base import Agents
from backend.app.agents.posting_changes import changed_requirement_ids
from backend.app.agents.posting_extract import extract_requirements
from backend.app.graph.orchestrator import Orchestrator
from backend.app.services.outbox import Outbox
from backend.app.services.profiles import Profiles
from contracts import AgentResponse, AgentState, Decision, Event, EventType, Posting, hash_evidence


def _now() -> datetime:
    return datetime.now(timezone.utc)


class SavedPostings:
    def __init__(self, agents: Agents, profiles: Profiles, outbox: Outbox,
                 saver: InMemorySaver | PostgresSaver, sessions, *, locks: ConnectionPool | None = None,
                 now: Callable[[], datetime] = _now):
        if isinstance(saver, PostgresSaver) and locks is None:
            raise ValueError("PostgreSQL에는 대화 잠금용 연결 풀이 필요합니다.")
        self._agents, self._profiles, self._outbox = agents, profiles, outbox
        self._saver, self._sessions, self._locks, self._now = saver, sessions, locks, now
        self._reader = Orchestrator(agents, outbox, saver, now)

    @contextmanager
    def _turn(self, session_id: str, user_id: str, posting_id: str):
        thread = db.thread_id(session_id, user_id, posting_id)
        lock = db._locked(self._locks, session_id, thread) if self._locks else self._sessions.lock
        with lock:
            if not self._sessions.valid(session_id):
                raise PermissionError("세션이 초기화됐거나 끝났어요.")
            yield self._reader.state(session_id, user_id, posting_id) or {}

    def _ids(self, session_id: str, user_id: str) -> list[str]:
        # JSON 배열의 앞 두 원소까지 일치시킨다. 사용자 이름의 %, _, 따옴표도 문자 그대로다.
        prefix = json.dumps([session_id, user_id])[:-1] + ", "
        if isinstance(self._saver, InMemorySaver):
            with self._sessions.lock:
                threads = [key for key in self._saver.storage if key.startswith(prefix)]
        else:
            with self._saver.conn.connection() as conn:
                rows = conn.execute("select distinct thread_id from proofit_private.checkpoints "
                                    "where left(thread_id, %s) = %s", (len(prefix), prefix))
                threads = [row["thread_id"] for row in rows]
        return sorted(json.loads(thread)[2] for thread in threads)

    def list(self, session_id: str, user_id: str) -> list[Posting]:
        saved = []
        for key in self._ids(session_id, user_id):
            with self._turn(session_id, user_id, key) as state:
                if posting := state.get("done_posting"):
                    saved.append(posting)
        return saved

    def _handle(self, event: Event, resolve: Callable[[], Posting]) -> AgentResponse:
        # 요청마다 원문을 고정한다. 다른 사용자의 동시 요청과 공고를 공유하지 않는다.
        def load(state: AgentState) -> AgentState:
            posting = resolve()
            changed = changed_requirement_ids(state["previous_posting"], posting)
            return {"posting": posting, "changed_requirement_ids": changed}

        agents = replace(self._agents, posting=load)
        return Orchestrator(agents, self._outbox, self._saver, self._now).handle(event)

    def receive(self, session_id: str, user_id: str, posting: Posting) -> AgentResponse | None:
        """서버가 확인한 버전만 등록한다. 중복이나 늦게 도착한 구버전은 건너뛴다."""
        if not posting.raw_text.strip():
            raise ValueError("공고 원문이 필요합니다.")
        with self._turn(session_id, user_id, posting.posting_id) as state:
            previous = state.get("done_posting")
            if previous and posting.version == previous.version and posting != previous:
                raise ValueError("같은 버전의 공고 내용이 다릅니다.")
            if previous and posting.version <= previous.version:
                return None
            return self._register(session_id, user_id, posting.posting_id, posting.version, lambda: posting)

    def receive_text(self, session_id: str, user_id: str, *, posting_id: str, company: str,
                     position: str, raw_text: str, deadline: datetime | None, expected_version: int,
                     llm=None) -> AgentResponse | None:
        """최초 등록은 expected_version=0, 정정은 화면에서 본 버전을 보낸다."""
        if not raw_text.strip():
            raise ValueError("공고 원문이 필요합니다.")
        with self._turn(session_id, user_id, posting_id) as state:
            previous = state.get("done_posting")
            version = previous.version if previous else 0
            if previous and (previous.raw_text, previous.company, previous.position, previous.deadline) == (
                    raw_text, company, position, deadline):
                return None
            if expected_version != version:
                raise ValueError("공고가 변경됐어요. 최신 버전을 확인해 주세요.")

            # 총괄의 posting 단계 안에서 추출해야 정정본을 읽지 못해도 이전 승인이 무효가 된다.
            def extract() -> Posting:
                requirements = extract_requirements(raw_text, previous.requirements if previous else None, llm)
                return Posting(posting_id=posting_id, version=version + 1, company=company, position=position,
                               raw_text=raw_text, deadline=deadline, requirements=requirements)

            return self._register(session_id, user_id, posting_id, version + 1, extract)

    def _register(self, session_id: str, user_id: str, posting_id: str, version: int,
                  resolve: Callable[[], Posting]) -> AgentResponse:
        profile = self._profiles.get(session_id, user_id)
        event = Event(event_id=f"posting-{version}", type=EventType.POSTING_RECEIVED,
                      session_id=session_id, user_id=user_id, posting_id=posting_id,
                      posting_version=version, evidence_hash=hash_evidence(profile.evidence),
                      received_at=self._now())
        return self._handle(event, resolve)

    def recover_results(self, session_id: str, user_id: str, events: dict[str, str]) -> dict[str, AgentResponse]:
        """중단된 작업이 실제로 완료한 사건만 복원한다. 다른 작업의 과거 ACTION은 제외한다."""
        results = {}
        for key, event_id in events.items():
            with self._turn(session_id, user_id, key) as state:
                response = state.get("response")
                if response and response.event_id == event_id and event_id in state.get("done_event_ids", []):
                    results[key] = response
        return results

    def reassess(self, session_id: str, user_id: str, works, added, *,
                 before_event: Callable[[Event], None] | None = None,
                 after_event: Callable[[Event, AgentState, AgentState, AgentResponse], None] | None = None,
                 ) -> dict[str, AgentResponse]:
        """Works.event로 보류 공고마다 사건을 만든다. 같은 등록 결과로 재시도할 수 있다.

        after_event는 대화 잠금 안에서 재평가 전·후 상태와 응답을 받는다(판단 변화 알림, #111).
        """
        results = {}
        if not added.evidence_ids:
            return results
        for key in self._ids(session_id, user_id):
            with self._turn(session_id, user_id, key) as state:
                posting = state.get("done_posting")
                response = state.get("response")
                held = state.get("held", response and response.decision == Decision.HOLD)
                if not posting or not held or state.get("done_evidence_hash") == added.evidence_hash:
                    continue
                if posting.deadline and posting.deadline <= self._now():
                    continue
                event = works.event(session_id, user_id, key, posting.version, added)
                if before_event:
                    before_event(event)
                results[key] = self._handle(event, lambda: posting)
                if after_event:
                    after_event(event, state, self._reader.state(session_id, user_id, key) or {}, results[key])
        return results
