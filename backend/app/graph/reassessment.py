"""Evidence matching and decision stage for an already resolved posting."""

import unicodedata
from collections.abc import Collection, Mapping, Sequence

from contracts.event import EventType
from contracts.response import Citation, Decision, MatchStatus, RequirementMatch, SourceType
from contracts.state import AgentState, Evidence, EvidenceKind, Preparation, RequirementLevel, hash_evidence


def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def reassess(
    state: AgentState,
    *,
    preferred_positions: Collection[str],
    verified_author_ids: Collection[str],
    requirement_terms: Mapping[str, Sequence[str]],
    previous_evidence: Sequence[Evidence] = (),
) -> AgentState:
    """Evaluate one posting using evidence already scoped to the event's user.

    The caller supplies reviewed search phrases per requirement, a verified author
    list, and the prior evidence snapshot for the same user and posting.
    Phrase hits identify partial support. A TIL hit records a self-reported claim.
    """
    event = state["event"]
    posting = state["posting"]
    evidence = state.get("evidence", [])
    if (event.posting_id, event.posting_version) != (posting.posting_id, posting.version):
        raise ValueError("사건과 평가할 공고의 ID 또는 버전이 다릅니다.")
    if event.evidence_hash != hash_evidence(evidence):
        raise ValueError("사건의 근거 해시와 평가할 근거가 다릅니다.")

    result: AgentState = {"matches": [], "citations": [], "ask_user": None}
    preferences = {normalized(position) for position in preferred_positions}
    if preferences and normalized(posting.position) not in preferences:
        return {**result, "decision": Decision.SILENT, "reason": "관심 직무에 해당하지 않습니다."}
    if posting.deadline is not None and posting.deadline <= event.received_at:
        return {**result, "decision": Decision.SILENT, "reason": "이미 마감된 공고입니다."}

    previous_keys = {(item.evidence_id, item.version) for item in previous_evidence}
    added_ids = set(event.evidence_ids)
    preparation = state.get("preparation", Preparation())
    prepared = set(preparation.document_done) & set(preparation.practice_done)
    personal_sources = [
        item for item in evidence
        if item.author_id and item.author_id in verified_author_ids
        and item.kind in (EvidenceKind.COMMIT, EvidenceKind.TIL)
    ]
    citations = {}
    required = []
    pending = []
    for requirement in posting.requirements:
        if requirement.level == RequirementLevel.REQUIRED:
            required.append(requirement)
        terms = {normalized(term) for term in requirement_terms.get(requirement.requirement_id, ())}
        terms.discard("")
        hits = [item for item in personal_sources if any(term in normalized(item.excerpt) for term in terms)]
        commits = [item for item in hits if item.kind == EvidenceKind.COMMIT]
        status = MatchStatus.UNVERIFIED
        if commits:
            status = MatchStatus.PARTIAL
        elif hits:
            status = MatchStatus.SELF_REPORTED
        result["matches"].append(RequirementMatch(
            requirement_id=requirement.requirement_id,
            status=status,
            evidence_ids=[item.evidence_id for item in hits],
        ))
        if requirement.level != RequirementLevel.REQUIRED or requirement.requirement_id in prepared:
            continue
        pending.append(requirement)
        if requirement.text not in posting.raw_text:
            continue
        new_commits = [
            item for item in commits
            if event.type == EventType.POSTING_RECEIVED
            or (item.evidence_id in added_ids and (item.evidence_id, item.version) not in previous_keys)
        ]
        if new_commits:
            citations["posting", requirement.requirement_id] = Citation(
                source_type=SourceType.POSTING, source_id=posting.posting_id,
                source_version=str(posting.version), location=requirement.requirement_id, quote=requirement.text,
            )
        for item in new_commits:
            citations["evidence", item.evidence_id] = Citation(
                source_type=SourceType.EVIDENCE, source_id=item.evidence_id,
                source_version=item.version, location=item.location, quote=item.excerpt,
            )

    if citations:
        return {
            **result, "decision": Decision.ACTION, "citations": list(citations.values()),
            "reason": "필수 요건에서 직접 맡은 작업을 확인했습니다. 확인된 범위의 대비 자료를 검토할 수 있습니다.",
        }
    if event.type == EventType.EVIDENCE_ADDED or (required and not pending):
        return {**result, "decision": Decision.SILENT, "reason": "새로 검토할 개인 증빙이 없습니다."}
    return {
        **result, "decision": Decision.HOLD, "reason": "필수 요건 또는 본인 작업을 확인할 자료가 부족합니다.",
        "ask_user": "공고의 필수 요건과 직접 구현한 범위를 확인할 수 있는 커밋을 연결해 주세요.",
    }
