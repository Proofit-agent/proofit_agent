"""총괄 뼈대: 사건 하나를 받아 판단, 대비 팩, 승인까지 잇는다.

    receive → posting → experience → fit ─┬─ ACTION → strategy ──────────┬→ respond → wait_approval
       │                                 ↑ ├─ SILENT, 재검색 2회 뒤 HOLD ──┤
       │                                 │ └─ HOLD → retry ─ 근거가 같음 ──┤
       │                                 └──────── 근거가 바뀜 ┘           │
       └─ 중복 ────────────────────────────────────────────────────────────┘

HOLD면 근거를 다시 읽어 바뀌었을 때만 다시 판단한다(최대 2회). 같은 근거로 다시 찾는 것은 모델을 다시 부를 뿐이다.
한 세션의 한 사용자와 공고가 대화(thread) 하나다. 새 사건이 와도 기다리던 승인이 유효하면 다시 기다린다.
에이전트가 예상한 이유로 실패하면(AgentFailure) HOLD로 알리고 상태를 실행 전으로 되돌린다. 같은 사건을 다시 보낼 수 있다.
"""
import hashlib
import json
import logging
from collections.abc import Callable, Collection
from datetime import datetime, timezone
from uuid import uuid4

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from backend.app.agents.base import AgentFailure, Agents, call
from backend.app.services.outbox import Outbox, Submission
from contracts import (CHECKPOINT_TYPES, AgentResponse, AgentState, Approval, ApprovalRequest, ApprovalStatus, Decision,
                       Event, EventType, MatchStatus, Posting, hash_evidence)

MAX_RETRIES = 2
log = logging.getLogger(__name__)

# 에이전트가 예상한 이유로 실패했을 때 사용자에게 보이는 이유. 모델 답 같은 내부 내용은 기록에만 남긴다
FAILED = {
    "posting": "공고 원문에서 요건을 정리하지 못했어요.",
    "experience": "등록한 작업물을 확인하지 못했어요.",
    "fit": "요건과 작업물을 대조하지 못했어요.",
    "strategy": "대비 팩의 문장과 질문을 만들지 못했어요.",
}
WITHDRAWN = "연결을 해제한 작업물을 쓴 결과라 거뒀어요."
WITHDRAWN_ASK = "이 공고의 요건을 보여줄 다른 작업물이 있으면 연결해 주세요."
RETRY_ASK = "잠시 후 같은 요청을 다시 보내 주세요."


class ApprovalError(Exception):
    """승인할 수 없는 요청. 화면은 최신 내용을 다시 보여줘야 한다."""


class GraphState(AgentState, total=False):
    """공통 상태에 총괄만 쓰는 값을 더한 것."""

    duplicate: bool
    response: AgentResponse
    past_approvals: list[Approval]  # 새 승인으로 바뀌기 전의 승인
    # 끝까지 처리한 사건의 기록. 중간에 실패한 사건은 남기지 않아 다시 보낼 수 있다.
    done_event_ids: list[str]
    held: bool  # SILENT(중복·무관한 작업물) 뒤에도 보류 공고를 다시 찾는다
    retried: bool  # HOLD 뒤 다시 읽은 근거가 달라 다시 판단한다
    done_posting: Posting
    done_evidence_hash: str
    # matches를 실제로 만든 근거의 해시(#115). 요건이 그대로라 이전 matches를 둔 사건에서는 바꾸지 않는다
    fit_evidence_hash: str
    fit_author_ids: list[str]
    withdrawn: bool  # 연결 해제로 결과를 거뒀다(#148). 다음 사건에서 모든 요건을 다시 판단한다


def memory_checkpointer() -> InMemorySaver:
    """서버를 끄면 사라진다. DB를 연결하면 바꾼다."""
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES))


def document_hash(sentence: str) -> str:
    return hashlib.sha256(sentence.encode()).hexdigest()


def _pending(state: GraphState) -> bool:
    approval = state.get("approval")
    return approval is not None and approval.status == ApprovalStatus.PENDING


def _invalidated(approval: Approval) -> Approval:
    return approval.model_copy(update={"status": ApprovalStatus.INVALIDATED})


def _find_approval(state: GraphState, approval_id: str) -> Approval | None:
    known = [*state.get("past_approvals", []), state.get("approval")]
    return next((a for a in known if a and a.approval_id == approval_id), None)


def _requirements(posting: Posting) -> dict:
    return {r.requirement_id: r for r in posting.requirements}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def build_graph(agents: Agents, outbox: Outbox, checkpointer: BaseCheckpointSaver, now: Callable[[], datetime] = _now):
    def receive(state: GraphState) -> GraphState:
        event = state["event"]
        # 작업물이 그대로여도 공고가 새 버전이면 다시 본다. 늦게 온 과거 버전은 다시 보지 않는다
        duplicate = event.event_id in state.get("done_event_ids", []) or (
            event.type == EventType.EVIDENCE_ADDED and event.evidence_hash == state.get("done_evidence_hash")
            and event.posting_version <= state["done_posting"].version)
        update: GraphState = {"duplicate": duplicate, "retry_count": 0, "previous_posting": state.get("done_posting")}
        if duplicate:
            update |= {"decision": Decision.SILENT, "reason": "이미 처리한 내용이에요.", "citations": [], "ask_user": None}
        return update

    def posting(state: GraphState) -> GraphState:
        update, previous = call(agents, "posting", state), state["previous_posting"]
        # 에이전트가 바뀐 요건을 빠뜨려도 이전 승인이 남지 않게 직접 비교한다
        changed = update["changed_requirement_ids"] or (
            previous and _requirements(previous) != _requirements(update["posting"]))
        if changed and _pending(state):
            update["approval"] = _invalidated(state["approval"])
        if state.get("withdrawn") and state["event"].posting_version == update["posting"].version:
            # 남은 근거는 새 근거가 아니어도 처음부터 다시 봐야 한다
            update = {**update, "changed_requirement_ids": [r.requirement_id for r in update["posting"].requirements]}
        return update

    def experience(state: GraphState) -> GraphState:
        update = call(agents, "experience", state)
        if _pending(state):
            # 승인받을 문장의 근거가 빠지거나 바뀌었으면 그 문장은 더 이상 쓸 수 없다
            old, new = ({e.evidence_id: e for e in items} for items in (state["evidence"], update["evidence"]))
            if any(i not in new or new[i] != old.get(i) for i in state["pack"].sentence.evidence_ids):
                update["approval"] = _invalidated(state["approval"])
        return update

    def fit(state: GraphState) -> GraphState:
        update = call(agents, "fit", state)
        # 실제 탐색한 경우에만 작성자와 해시를 함께 갱신한다. 판단 결과가 같아도 근거는 달라질 수 있다.
        if "fit_author_ids" in update:
            update = {**update, "fit_evidence_hash": state["event"].evidence_hash}
        return update

    def retry(state: GraphState) -> GraphState:
        # 경험 단계는 사건의 근거 해시와 다른 근거를 받지 않아 보통 같은 근거가 온다. 그때는 다시 찾지 않는다(#124).
        # 해시에 들지 않는 본인 작성자 확정이나 준비 기록이 판단 중에 바뀐 경우에만 다시 판단한다
        update = experience(state)
        if (update["evidence"], update["preparation"]) == (state["evidence"], state["preparation"]):
            return {"retried": False}
        return {**update, "retry_count": state["retry_count"] + 1, "retried": True}

    def strategy(state: GraphState) -> GraphState:
        pack, old = call(agents, "strategy", state)["pack"], state.get("approval")
        update: GraphState = {"pack": pack, "approval": None}
        if old:
            if old.status == ApprovalStatus.PENDING:
                old = _invalidated(old)
            update["past_approvals"] = [*state.get("past_approvals", []), old]
        if pack.sentence:
            update["approval"] = Approval(approval_id=f"approval-{state['run_id']}", pack_id=pack.pack_id,
                                          posting_version=pack.posting_version, status=ApprovalStatus.PENDING,
                                          document_hash=document_hash(pack.sentence.after))
        return update

    def respond(state: GraphState) -> GraphState:
        event, action = state["event"], state["decision"] == Decision.ACTION
        approval = state.get("approval")
        update: GraphState = {"response": AgentResponse(
            run_id=state["run_id"], event_id=event.event_id, decision=state["decision"], reason=state["reason"],
            citations=state["citations"], ask_user=state["ask_user"], pack_id=state["pack"].pack_id if action else None,
            approval_status=approval.status if action and approval else None)}
        if state["decision"] == Decision.SILENT:
            previous = state.get("response")
            update["held"] = state.get("held", bool(previous and previous.decision == Decision.HOLD))
        else:
            update["held"] = state["decision"] == Decision.HOLD
        if state.get("withdrawn") and event.type == EventType.EVIDENCE_ADDED and not state["duplicate"]:
            update["changed_requirement_ids"] = []  # 다시 보려고 채운 값이다. 공고 문구가 바뀐 것으로 알리지 않는다
        if not state["duplicate"]:
            update |= {"withdrawn": False, "done_event_ids": [*state.get("done_event_ids", []), event.event_id],
                       "done_posting": state["posting"], "done_evidence_hash": event.evidence_hash}
        return update

    def wait_approval(state: GraphState) -> GraphState:
        approval, event = state["approval"], state["event"]
        request = ApprovalRequest(**interrupt({"approval_id": approval.approval_id}))
        if (request.approval_id, request.document_hash) != (approval.approval_id, approval.document_hash):
            return {}  # 확인하는 사이에 새 문장으로 바뀌었다. 사용자가 보지 않은 문장이므로 계속 기다린다
        deadline = state["posting"].deadline
        if request.approve and deadline and now() >= deadline:
            return {"approval": _invalidated(approval)}  # 마감된 공고
        if request.approve:
            outbox.add(Submission(approval_id=approval.approval_id, session_id=event.session_id, user_id=event.user_id,
                                  posting_id=event.posting_id, posting_version=approval.posting_version,
                                  sentence=state["pack"].sentence.after))
        status = ApprovalStatus.APPROVED if request.approve else ApprovalStatus.REJECTED
        return {"approval": approval.model_copy(update={"status": status})}

    def after_fit(state: GraphState) -> str:
        if state["decision"] == Decision.ACTION:
            return "strategy"
        return "retry" if state["decision"] == Decision.HOLD and state["retry_count"] < MAX_RETRIES else "respond"

    graph = StateGraph(GraphState)
    for node in (receive, posting, experience, fit, retry, strategy, respond, wait_approval):
        # 상태 값과 이름이 겹치지 않게 앞에 표시를 붙인다
        graph.add_node(f"step_{node.__name__}", node)
    graph.add_edge(START, "step_receive")
    graph.add_conditional_edges("step_receive", lambda s: "step_respond" if s["duplicate"] else "step_posting",
                                ["step_respond", "step_posting"])
    graph.add_edge("step_posting", "step_experience")
    graph.add_edge("step_experience", "step_fit")
    graph.add_conditional_edges("step_fit", lambda s: f"step_{after_fit(s)}",
                                ["step_strategy", "step_retry", "step_respond"])
    graph.add_conditional_edges("step_retry", lambda s: "step_fit" if s["retried"] else "step_respond",
                                ["step_fit", "step_respond"])
    graph.add_edge("step_strategy", "step_respond")
    graph.add_conditional_edges("step_respond", lambda s: "step_wait_approval" if _pending(s) else END,
                                ["step_wait_approval", END])
    graph.add_conditional_edges("step_wait_approval", lambda s: "step_wait_approval" if _pending(s) else END,
                                ["step_wait_approval", END])
    return graph.compile(checkpointer=checkpointer)


class Orchestrator:
    """서버가 쓰는 입구. session_id는 서버가 쿠키에서 읽은 값이어야 한다."""

    def __init__(self, agents: Agents, outbox: Outbox, checkpointer: BaseCheckpointSaver,
                 now: Callable[[], datetime] = _now):
        self._graph, self._checkpointer = build_graph(agents, outbox, checkpointer, now), checkpointer

    @staticmethod
    def _config(session_id: str, user_id: str, posting_id: str) -> dict:
        return {"configurable": {"thread_id": json.dumps([session_id, user_id, posting_id])}}

    def handle(self, event: Event) -> AgentResponse:
        """사건 하나를 처리한다. 에이전트가 예상한 이유로 실패하면 HOLD로 알리고, 상태를 실행 전으로 되돌린다.

        되돌리므로 실패한 사건은 처리 완료로 남지 않고, 기다리던 승인은 바로 다시 누를 수 있다.
        버그 같은 다른 예외는 되돌리지 않는다. 그 뒤에는 다음 사건이 끝까지 처리될 때까지 승인을 누를 수 없다.
        """
        config, run_id = self._config(event.session_id, event.user_id, event.posting_id), uuid4().hex
        before = self._graph.get_state(config)
        try:
            self._graph.invoke({"event": event, "run_id": run_id}, config)
        except AgentFailure as error:
            log.warning("run %s: %s 에이전트 실패: %s", run_id, error.agent, error)
            self._restore(config, before, event, error.agent)
            return AgentResponse(run_id=run_id, event_id=event.event_id, decision=Decision.HOLD,
                                 reason=FAILED.get(error.agent, "사건을 처리하지 못했어요."), citations=[],
                                 ask_user=RETRY_ASK)
        return self._graph.get_state(config).values["response"]

    def _restore(self, config: dict, before, event: Event, failed: str) -> None:
        """실패한 실행이 중간까지 쓴 값(공고, 근거)을 버리고 실행 전 상태를 최신으로 만든다.

        단, 실패한 실행이 기다리던 승인을 무효화했다면(공고 요건 변경, 승인 문장의 근거 변경) 그 무효화는 남긴다.
        무효화는 사실이 바뀌었다는 뜻이라, 되돌리면 옛 공고에 맞춘 문장을 승인할 수 있게 된다(S03).
        새 버전 공고를 읽지 못한 경우도 요건이 바뀌었을 수 있어 무효화한다.

        요청을 하나씩 처리한다고 가정한다. 같은 대화의 다른 요청이 before 이후에 끝나면 되돌리면서 그 결과가 사라진다.
        API가 요청을 동시에 받게 되면 대화별 잠금이 필요하다.
        """
        if not before.values:  # 이 대화의 첫 사건이었다. DB 체크포인터로 바꿀 때 delete_thread를 지원하는지 확인한다
            self._checkpointer.delete_thread(config["configurable"]["thread_id"])
            return
        waiting, now = before.values.get("approval"), self._graph.get_state(config).values.get("approval")
        pending = waiting is not None and waiting.status == ApprovalStatus.PENDING
        # 승인 대기 중이었는지는 interrupt가 아니라 승인 상태로 본다. 버그 예외로 멈춘 뒤에는 interrupt가 없다
        invalidated = pending and now and now.approval_id == waiting.approval_id and now.status == ApprovalStatus.INVALIDATED
        # 새 버전 공고를 받았는데 읽지 못했다. 요건이 바뀌었는지 모르므로 옛 문장의 승인을 막는다
        unread = pending and failed == "posting" and event.posting_version > waiting.posting_version
        if invalidated or unread:  # 무효화만 얹고 승인 대기는 끝낸다
            self._graph.update_state(before.config, {"approval": _invalidated(waiting)}, as_node="step_respond")
        elif before.interrupts:  # 승인을 기다리고 있었다. 그 지점을 다시 돌려 다시 기다리게 한다
            self._graph.invoke(None, before.config)
        else:  # 끝난 실행 뒤였다. 그때 값으로 새 체크포인트를 만든다
            self._graph.update_state(before.config, {}, as_node="step_respond")

    def state(self, session_id: str, user_id: str, posting_id: str) -> GraphState | None:
        """저장된 상태. 다른 세션의 것이면 없는 것처럼 None이다."""
        return self._graph.get_state(self._config(session_id, user_id, posting_id)).values or None

    def withdraw(self, session_id: str, user_id: str, posting_id: str, evidence_ids: Collection[str]) -> bool:
        """지금 등록된 근거(evidence_ids)에 없는 근거를 대화에서 뺀다(#148). 그 근거를 쓴 결과였으면 거두고 True다.

        거둔 결과는 승인 대기를 무효로 하고 HOLD로 둔다. 다시 평가할 수 있게 근거 사건의 처리 기록도 지운다.
        이미 승인해 모의 지원함에 남은 기록은 바꾸지 않는다. 뺄 것이 없으면 아무것도 쓰지 않아 여러 번 불러도 된다.
        같은 대화의 다른 요청과 겹치지 않게 대화 잠금 안에서 부른다.
        """
        config = self._config(session_id, user_id, posting_id)
        state = self._graph.get_state(config).values
        gone = {e.evidence_id for e in state.get("evidence", [])} - set(evidence_ids)
        if not gone:
            return False
        left = [e for e in state["evidence"] if e.evidence_id not in gone]
        before, after = hash_evidence(state["evidence"]), hash_evidence(left)
        update: GraphState = {"evidence": left, "done_event_ids": [
            i for i in state.get("done_event_ids", []) if not i.startswith("evidence-")]}
        # 쓰지 않은 근거만 빠졌으면 판단은 그대로다. 기준 해시만 옮겨 모델을 다시 부르지 않게 한다
        update |= {key: after for key in ("done_evidence_hash", "fit_evidence_hash") if state.get(key) == before}
        pack, approval, response = state.get("pack"), state.get("approval"), state.get("response")
        used = {i for m in state.get("matches", []) for i in m.evidence_ids}
        used |= {c.source_id for c in [*state.get("citations", []), *(response.citations if response else [])]}
        if pack:
            used |= {i for q in pack.questions for i in q.evidence_ids}
            used |= set(pack.sentence.evidence_ids) if pack.sentence else set()
        if not used & gone:
            self._graph.update_state(config, update, as_node="step_respond")
            if _pending(state):  # 문장은 그대로 쓸 수 있다. 다시 승인을 기다린다
                self._graph.invoke(None, config)
            return False
        matches = []
        for match in state.get("matches", []):
            kept = [i for i in match.evidence_ids if i not in gone]
            matches.append(match.model_copy(update={
                "evidence_ids": kept, "status": match.status if kept else MatchStatus.UNVERIFIED}))
        update |= {"matches": matches, "citations": [], "pack": None, "approval": None, "decision": Decision.HOLD,
                   "reason": WITHDRAWN, "ask_user": WITHDRAWN_ASK, "held": True, "withdrawn": True,
                   "done_evidence_hash": "", "fit_evidence_hash": ""}
        if approval:
            closed = _invalidated(approval) if approval.status == ApprovalStatus.PENDING else approval
            update["past_approvals"] = [*state.get("past_approvals", []), closed]
        if response:
            update["response"] = response.model_copy(update={
                "decision": Decision.HOLD, "reason": WITHDRAWN, "ask_user": WITHDRAWN_ASK, "citations": [],
                "pack_id": None, "approval_status": None})
        self._graph.update_state(config, update, as_node="step_respond")
        return True

    def answer(self, session_id: str, user_id: str, posting_id: str, request: ApprovalRequest) -> Approval:
        """승인 또는 거절. 이미 끝난 승인을 다시 누르면 아무 일도 하지 않고 현재 상태를 돌려준다.

        돌려주는 값은 항상 사용자가 누른 그 승인이다. 공고가 마감됐으면 invalidated다.
        """
        config = self._config(session_id, user_id, posting_id)
        snapshot = self._graph.get_state(config)
        approval = _find_approval(snapshot.values, request.approval_id)
        if approval is None:
            raise ApprovalError("승인 요청을 찾을 수 없습니다.")
        if approval.document_hash != request.document_hash:
            raise ApprovalError("화면에서 본 문장이 저장된 문장과 다릅니다.")
        if approval.status != ApprovalStatus.PENDING:
            return approval
        if not snapshot.interrupts:
            raise ApprovalError("새 사건을 처리하는 중입니다. 잠시 후 다시 시도해 주세요.")
        self._graph.invoke(Command(resume=request.model_dump()), config)
        return _find_approval(self._graph.get_state(config).values, request.approval_id)
