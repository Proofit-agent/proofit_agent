"""가짜 에이전트. 검색과 모델 없이 예제 데이터와 정해진 표로 답한다.

전체 흐름을 먼저 연결하려고 만들었다. 여기서 나온 결과는 실제 실행 결과로 기록하지 않는다.
정답지(data/examples/expected)는 읽지 않는다.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.agents.base import Agents
from contracts import (AgentState, Citation, Decision, Event, EventType, Evidence, MatchStatus, Posting, Preparation,
                       PrepPack, RequirementMatch, hash_evidence)

EXAMPLES = Path(__file__).resolve().parents[3] / "data" / "examples"

# 실제 적합도 검증이 생기면 사라질 표. 일부 요건만 들어 있다.
EVIDENCE_FOR = {
    "rag-pipeline": ["RAG-CHUNK", "RAG-TABLE"],
    "llm-eval": ["RAG-CALC", "RAG-DEVSET"],
    "ops-monitoring": ["RAG-LOG", "RAG-COST"],
}


def _load(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def _evidence() -> dict[str, Evidence]:
    return {e["evidence_id"]: Evidence(**e) for e in _load("portfolios/evidence.json")["items"]}


def _user(user_id: str) -> dict:
    return next(u for u in _load("portfolios/users.json")["users"] if u["user_id"] == user_id)


def _posting(posting_id: str, version: int, suffix: str = "") -> Posting | None:
    name = f"{posting_id}-v{version}{suffix}.md"
    path = EXAMPLES / "jobs" / name
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    header = dict(line.split(": ", 1) for line in text.split("---")[1].strip().splitlines())
    return Posting(posting_id=posting_id, version=version, company=header["company"], position=header["position"],
                   requirements=_load("jobs/requirements.json")["postings"][name], raw_text=text)


def posting_agent(state: AgentState, suffix: str = "") -> AgentState:
    event, previous = state["event"], state["previous_posting"]
    if previous and event.posting_version < previous.version:
        return {"posting": previous, "changed_requirement_ids": []}  # 과거 버전
    posting = _posting(event.posting_id, event.posting_version, suffix)
    if posting is None:
        raise LookupError(f"예제에 없는 공고: {event.posting_id} V{event.posting_version}")
    if event.type == EventType.EVIDENCE_ADDED:
        return {"posting": posting, "changed_requirement_ids": []}
    # 예제 사용자는 바로 앞 버전을 이미 본 것으로 친다
    previous = previous or _posting(event.posting_id, event.posting_version - 1)
    old = {r.requirement_id: r for r in previous.requirements} if previous else {}
    new = {r.requirement_id: r for r in posting.requirements}
    return {"posting": posting, "changed_requirement_ids": [i for i in {**new, **old} if old.get(i) != new.get(i)]}


def experience_agent(state: AgentState) -> AgentState:
    """본인이 작성했다고 확인된 근거만 넘긴다."""
    event, user, items = state["event"], _user(state["event"].user_id), _evidence()
    ids = [*user["registered_evidence_ids"], *event.evidence_ids, *(e.evidence_id for e in state.get("evidence", []))]
    mine = [items[i] for i in dict.fromkeys(ids) if items[i].author_id in user["confirmed_author_ids"]]
    return {"evidence": mine, "preparation": Preparation(practice_done=user["practice_done"],
                                                         document_done=user["document_done"])}


def _prepared(requirement_id: str, preparation: Preparation) -> bool:
    practiced = requirement_id in preparation.practice_done or requirement_id not in EVIDENCE_FOR
    return practiced and requirement_id in preparation.document_done


def fit_agent(state: AgentState) -> AgentState:
    event, posting, preparation = state["event"], state["posting"], state["preparation"]
    evidence = {e.evidence_id: e for e in state["evidence"]}
    matches = []
    for r in posting.requirements:
        ids = [i for i in EVIDENCE_FOR.get(r.requirement_id, []) if i in evidence]
        matches.append(RequirementMatch(requirement_id=r.requirement_id, evidence_ids=ids, note="가짜 결과",
                                        status=MatchStatus.PARTIAL if ids else MatchStatus.UNVERIFIED))

    def result(decision: Decision, reason: str, citations=(), ask_user=None) -> AgentState:
        return {"matches": matches, "decision": decision, "reason": reason, "citations": list(citations),
                "ask_user": ask_user}

    if not posting.requirements:
        return result(Decision.HOLD, "바뀐 요건을 공고 원문에서 확인할 수 없어요.",
                      ask_user="변경된 자격 요건이 적힌 공고 원문을 붙여넣어 주시겠어요?")
    if event.type == EventType.EVIDENCE_ADDED:
        target = [m for m in matches if set(m.evidence_ids) & set(event.evidence_ids)]
    else:
        target = [m for m in matches if m.requirement_id in state["changed_requirement_ids"]]
    target = [m for m in target if not _prepared(m.requirement_id, preparation)]
    usable = [m for m in target if m.evidence_ids]
    if usable:
        texts = {r.requirement_id: r.text for r in posting.requirements}
        citations = [Citation(source_type="posting", source_id=posting.posting_id, source_version=str(posting.version),
                              location=m.requirement_id, quote=texts[m.requirement_id]) for m in usable]
        citations += [Citation(source_type="evidence", source_id=i, source_version=evidence[i].version,
                               location=evidence[i].location, quote=evidence[i].excerpt.splitlines()[0])
                      for i in dict.fromkeys(i for m in usable for i in m.evidence_ids)]
        return result(Decision.ACTION, "직접 맡은 작업이 확인된 요건이 있고 준비할 일이 남았어요.", citations)
    if target:
        return result(Decision.HOLD, "요건에 쓸 수 있는 본인 작업을 확인할 수 없어요.",
                      ask_user="직접 하신 부분을 확인할 수 있는 커밋이나 PR이 있나요?")
    return result(Decision.SILENT, "새로 준비할 일이 없어요.")


def strategy_agent(state: AgentState) -> AgentState:
    posting, preparation = state["posting"], state["preparation"]
    titles = {e.evidence_id: e.title for e in state["evidence"]}
    cited = {c.source_id for c in state["citations"]}
    target = [m for m in state["matches"] if cited & set(m.evidence_ids)]
    ids = [i for m in target for i in m.evidence_ids]
    sentence, questions = None, []
    if any(m.requirement_id not in preparation.document_done for m in target):
        sentence = {"before": _user(state["event"].user_id)["resume_sentence"], "evidence_ids": ids,
                    "after": "[예시 문장] 직접 맡은 일: " + ", ".join(titles[i] for i in ids)}
    if any(m.requirement_id not in preparation.practice_done for m in target):
        asks = ("왜 이 방법을 골랐나요?", "가장 어려웠던 점은 무엇인가요?", "결과를 어떻게 확인했나요?")
        questions = [{"question_id": f"q{n}", "text": f"[예시 질문] {titles[ids[0]]}: {ask}", "evidence_ids": ids[:1]}
                     for n, ask in enumerate(asks, 1)]
    return {"pack": PrepPack(pack_id=f"pack-{state['run_id']}", posting_id=posting.posting_id,
                             posting_version=posting.version, matches=state["matches"], sentence=sentence,
                             questions=questions, gap="[예시 보완점] 근거가 없는 필수 요건을 확인해 보세요.")}


FAKE_AGENTS = Agents(posting=posting_agent, experience=experience_agent, fit=fit_agent, strategy=strategy_agent)


def example_event(event_id: str, user_id: str, posting_id: str, version: int, added: tuple[str, ...] = (),
                  session_id: str = "session-1") -> Event:
    """예제 사건을 만든다. 실제 서비스에서는 서버가 만든다."""
    items = _evidence()
    ids = dict.fromkeys([*_user(user_id)["registered_evidence_ids"], *added])
    return Event(event_id=event_id, session_id=session_id, user_id=user_id, posting_id=posting_id,
                 posting_version=version, evidence_ids=list(added), evidence_hash=hash_evidence(items[i] for i in ids),
                 type=EventType.EVIDENCE_ADDED if added else EventType.POSTING_RECEIVED,
                 received_at=datetime.now(timezone(timedelta(hours=9))))
