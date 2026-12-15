"""Evidence matching and decision stage for an already resolved posting."""

import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence

from backend.app.agents.base import Agent
from backend.app.services.profiles import Profiles

from contracts.event import EventType
from contracts.response import Citation, Decision, MatchStatus, RequirementMatch, SourceType
from contracts.state import AgentState, Evidence, EvidenceKind, Preparation, RequirementLevel


def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


_FILE_LINE_RANGES = re.compile(r"(.+?):([0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*)(?:, |$)")


def _source_quotes(item: Evidence) -> list[tuple[str, str]]:
    """Recover individual locations from a combined commit message and code excerpt."""
    message_location = "커밋 메시지"
    prefix = message_location + ", "
    if item.kind != EvidenceKind.COMMIT or not item.location.startswith(prefix):
        return [(item.location, item.excerpt)]

    locations = item.location.removeprefix(prefix)
    file_ranges = _FILE_LINE_RANGES.findall(locations)
    if ", ".join(f"{path}:{ranges}" for path, ranges in file_ranges) != locations:
        return []

    lines = item.excerpt.splitlines()
    code_locations = []
    for path, ranges in file_ranges:
        for span in ranges.split(","):
            first, _, last = span.partition("-")
            try:
                start, end = int(first), int(last or first)
            except ValueError:
                return []
            if not 1 <= start <= end or end - start + 1 > len(lines) - len(code_locations):
                return []
            code_locations.extend(f"{path}:{number}" for number in range(start, end + 1))

    # GitHub and the fixtures append code after message lines in file and line order.
    code_start = len(lines) - len(code_locations)
    messages = [(message_location, line) for line in lines[:code_start]]
    return messages + list(zip(code_locations, lines[code_start:]))


def reassess(
    state: AgentState,
    *,
    preferred_positions: Collection[str],
    verified_author_ids: Collection[str],
    requirement_terms: Mapping[str, Sequence[str]],
    previous_evidence: Sequence[Evidence] = (),
    document_only_requirement_ids: Collection[str] = (),
) -> AgentState:
    """Evaluate one posting using evidence already scoped to the event's user.

    The caller supplies reviewed search phrases per requirement, a verified author
    list, and the prior evidence snapshot for the same user and posting.
    The event hash describes all registered evidence before author filtering.
    Posting events evaluate changed requirements, or all if no list was supplied.
    Work-added events can use existing evidence for changed requirements and new
    evidence for unchanged requirements. Pass the IDs that only require documents
    (such as submission materials) to waive interview practice for those items.
    Phrase hits identify partial support. A TIL hit records a self-reported claim.
    """
    event = state["event"]
    posting = state["posting"]
    evidence = state.get("evidence", [])
    is_posting_event = event.type == EventType.POSTING_RECEIVED
    changed_ids = state.get("changed_requirement_ids")
    # The comparison stage keeps the latest posting when an older version arrives.
    older_posting = changed_ids == [] and event.posting_version < posting.version
    if event.posting_id != posting.posting_id or (event.posting_version != posting.version and not older_posting):
        raise ValueError("사건과 평가할 공고의 ID 또는 버전이 다릅니다.")
    result: AgentState = {"matches": [], "citations": [], "ask_user": None}
    if is_posting_event and (older_posting or changed_ids == []):
        return {**result, "decision": Decision.SILENT, "reason": "공고에서 새로 검토할 요건이 없습니다."}
    targets = set(changed_ids or ())
    preferences = {normalized(position) for position in preferred_positions}
    if preferences and normalized(posting.position) not in preferences:
        return {**result, "decision": Decision.SILENT, "reason": "관심 직무에 해당하지 않습니다."}
    if posting.deadline is not None and posting.deadline <= event.received_at:
        return {**result, "decision": Decision.SILENT, "reason": "이미 마감된 공고입니다."}

    previous_keys = {(item.evidence_id, item.version) for item in previous_evidence}
    added_ids = set(event.evidence_ids)
    preparation = state.get("preparation", Preparation())
    prepared = set(preparation.document_done) & (set(preparation.practice_done) | set(document_only_requirement_ids))
    personal_sources = [
        (item, _source_quotes(item)) for item in evidence
        if item.author_id and item.author_id in verified_author_ids
        and item.kind in (EvidenceKind.COMMIT, EvidenceKind.TIL)
    ]
    citations = {}
    required = []
    pending = False
    for requirement in posting.requirements:
        if requirement.level == RequirementLevel.REQUIRED:
            required.append(requirement)
        terms = {normalized(term) for term in requirement_terms.get(requirement.requirement_id, ())}
        terms.discard("")
        hits = []
        for item, quotes in personal_sources:
            matching_quotes = [
                (location, quote) for location, quote in quotes
                if any(term in normalized(quote) for term in terms)
            ]
            if matching_quotes:
                hits.append((item, matching_quotes))
        commits = [(item, quotes) for item, quotes in hits if item.kind == EvidenceKind.COMMIT]
        status = MatchStatus.UNVERIFIED
        if commits:
            status = MatchStatus.PARTIAL
        elif hits:
            status = MatchStatus.SELF_REPORTED
        result["matches"].append(RequirementMatch(
            requirement_id=requirement.requirement_id,
            status=status,
            evidence_ids=[item.evidence_id for item, _ in hits],
        ))
        if requirement.level != RequirementLevel.REQUIRED or requirement.requirement_id in prepared:
            continue
        changed = requirement.requirement_id in targets
        if is_posting_event and changed_ids is not None and not changed:
            continue
        if is_posting_event or changed:
            pending = True
        if requirement.text not in posting.raw_text:
            continue
        eligible_commits = [
            (item, quotes) for item, quotes in commits
            if is_posting_event or changed
            or (item.evidence_id in added_ids and (item.evidence_id, item.version) not in previous_keys)
        ]
        if eligible_commits:
            citations["posting", requirement.requirement_id] = Citation(
                source_type=SourceType.POSTING, source_id=posting.posting_id,
                source_version=str(posting.version), location=requirement.requirement_id, quote=requirement.text,
            )
        for item, quotes in eligible_commits:
            for location, quote in quotes:
                citations["evidence", item.evidence_id, location, quote] = Citation(
                    source_type=SourceType.EVIDENCE, source_id=item.evidence_id,
                    source_version=item.version, location=location, quote=quote,
                )

    if citations:
        return {
            **result, "decision": Decision.ACTION, "citations": list(citations.values()),
            "reason": "필수 요건에서 직접 맡은 작업을 확인했습니다. 확인된 범위의 대비 자료를 검토할 수 있습니다.",
        }
    if (not is_posting_event and not targets) or (required and not pending):
        return {**result, "decision": Decision.SILENT, "reason": "새로 검토할 개인 증빙이 없습니다."}
    return {
        **result, "decision": Decision.HOLD, "reason": "필수 요건 또는 본인 작업을 확인할 자료가 부족합니다.",
        "ask_user": "공고의 필수 요건과 직접 구현한 범위를 확인할 수 있는 커밋을 연결해 주세요.",
    }


def reassessment_agent(
    profiles: Profiles,
    requirement_terms: Mapping[str, Sequence[str]],
    *,
    preferred_positions: Collection[str] = (),
    document_only_requirement_ids: Collection[str] = (),
) -> Agent:
    """총괄의 적합도 자리에 넣는다. 본인 작성자는 사용자가 고른 목록에서 읽는다.

    이번에 추가된 근거는 사건의 evidence_ids로 안다. 같은 근거를 다시 보낸 사건은 총괄이 먼저 거른다.
    검색어 표는 모델 판단으로 바꾸기 전까지 쓰는 임시 표다.
    """
    def run(state: AgentState) -> AgentState:
        event = state["event"]
        return reassess(
            state,
            preferred_positions=preferred_positions,
            verified_author_ids=profiles.get(event.session_id, event.user_id).confirmed_author_ids,
            requirement_terms=requirement_terms,
            document_only_requirement_ids=document_only_requirement_ids,
        )

    return run
