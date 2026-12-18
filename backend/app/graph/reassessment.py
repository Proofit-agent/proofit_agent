"""Evidence matching and decision stage for an already resolved posting."""

import re
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence

from backend.app.agents.base import Agent
from backend.app.agents.fit_search import Support, document_only_ids, find_support
from backend.app.services.profiles import Profiles

from contracts.event import EventType
from contracts.response import Citation, Decision, MatchStatus, RequirementMatch, SourceType
from contracts.state import AgentState, Evidence, EvidenceKind, Preparation, Requirement, RequirementLevel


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
    find: Callable[[list[Evidence]], Mapping[str, Support]] | None = None,
    classify: Callable[[list[Requirement]], Collection[str]] | None = None,
    unconfirmed_commits: bool = False,
    kept_matches: Mapping[str, RequirementMatch] | None = None,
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

    find를 주면 검색어 표 대신 모델이 찾은 근거를 쓴다. 본인 근거를 받아 요건 ID별 Support를 돌려준다.
    일찍 SILENT로 끝나는 사건에서는 부르지 않는다. 판단 규칙(ACTION/HOLD/SILENT)은 검색어 표와 같다.

    classify를 주면 문서는 끝났고 연습은 안 한 필수 요건 중 문서만 갖추면 되는 요건의 ID를 돌려받는다.
    find와 같이 일찍 SILENT로 끝나는 사건(요건 그대로·관심 직무 아님·마감)에서는 부르지 않는다.

    unconfirmed_commits는 등록한 커밋이 있지만 그중 본인 작성자로 고른 것이 하나도 없다는 뜻이다(S09).
    이때 HOLD는 커밋을 더 달라고 하지 않고 어느 작업이 본인 것인지 묻는다.

    kept_matches는 다시 판단하지 않고 그대로 둘 요건별 마지막 판단이다(#115, kept_matches() 참고).
    공고 사건의 바뀌지 않은 요건만 들어오므로 인용과 판단에는 원래도 쓰이지 않는다.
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
    # 요건이 하나도 없는 공고는 바뀐 것이 없어서가 아니라 읽지 못한 것이다. 아래에서 원문을 다시 묻는다
    if is_posting_event and (older_posting or (changed_ids == [] and posting.requirements)):
        # 요건이 그대로라 다시 판단하지 않는다. 마지막으로 평가한 요건별 근거 연결은 그대로 둔다(경험 카드 #87)
        return {**result, "matches": list(state.get("matches", [])),
                "decision": Decision.SILENT, "reason": "공고에서 새로 검토할 요건이 없습니다."}
    targets = set(changed_ids or ())
    # 이번 사건이 다시 판단해야 하는 요건(작업물 사건, 바뀐 요건, 목록 없음)은 그대로 두지 않는다
    kept_matches = {key: match for key, match in (kept_matches or {}).items()
                    if is_posting_event and changed_ids is not None and key not in targets}
    preferences = {normalized(position) for position in preferred_positions}
    if preferences and normalized(posting.position) not in preferences:
        return {**result, "decision": Decision.SILENT, "reason": "관심 직무에 해당하지 않습니다."}
    if posting.deadline is not None and posting.deadline <= event.received_at:
        return {**result, "decision": Decision.SILENT, "reason": "이미 마감된 공고입니다."}
    if not posting.requirements and not older_posting:
        # 예: 요건이 첨부 이미지에만 있다(S04). 근거를 찾을 요건이 없으니 모델을 부르지 않는다
        changed = "변경된 " if posting.version > 1 else ""
        return {**result, "decision": Decision.HOLD, "reason": "공고 원문에서 자격 요건을 확인할 수 없습니다.",
                "ask_user": f"{changed}자격 요건과 제출 자료가 적힌 공고 원문을 붙여넣어 주시겠어요?"}

    previous_keys = {(item.evidence_id, item.version) for item in previous_evidence}
    added_ids = set(event.evidence_ids)
    preparation = state.get("preparation", Preparation())
    document_only = set(document_only_requirement_ids)
    if classify is not None:
        undecided = [r for r in posting.requirements
                     if r.level == RequirementLevel.REQUIRED and r.requirement_id in preparation.document_done
                     and r.requirement_id not in preparation.practice_done and r.requirement_id not in document_only]
        if undecided:
            document_only |= set(classify(undecided))
    prepared = set(preparation.document_done) & (set(preparation.practice_done) | document_only)
    personal_sources = [
        (item, _source_quotes(item)) for item in evidence
        if item.author_id and item.author_id in verified_author_ids
        and item.kind in (EvidenceKind.COMMIT, EvidenceKind.TIL)
    ]
    supports = find([item for item, _ in personal_sources]) if find else None
    citations = {}
    required = []
    pending = False
    for requirement in posting.requirements:
        if requirement.level == RequirementLevel.REQUIRED:
            required.append(requirement)
        if requirement.requirement_id in kept_matches:
            result["matches"].append(kept_matches[requirement.requirement_id])
            continue
        if supports is None:
            hits = _term_hits(requirement_terms.get(requirement.requirement_id, ()), personal_sources)
        else:
            hits = _model_hits(supports.get(requirement.requirement_id), personal_sources)
        commits = [(item, quotes) for item, quotes in hits if item.kind == EvidenceKind.COMMIT]
        status = MatchStatus.UNVERIFIED
        if commits:
            status = MatchStatus.PARTIAL
        elif hits:
            status = MatchStatus.SELF_REPORTED
        match = RequirementMatch(requirement_id=requirement.requirement_id, status=status,
                                 evidence_ids=[item.evidence_id for item, _ in hits])
        if supports is not None and (found := supports.get(requirement.requirement_id)):
            # 모델 판단(confirmed 등)과 정리 위치를 쓴다. 근거는 위에서 원문 위치까지 확인한 것만 남긴다
            match = found.match.model_copy(update={"evidence_ids": match.evidence_ids,
                                                   "status": found.match.status if hits else status})
        result["matches"].append(match)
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
    if unconfirmed_commits and not any(item.kind == EvidenceKind.COMMIT for item, _ in personal_sources):
        # 자료는 있지만 누구의 작업인지 모른다. 팀의 구현을 본인 것으로 쓰지 않도록 먼저 묻는다(S09)
        return {
            **result, "decision": Decision.HOLD, "reason": "등록한 작업물 중 본인이 작성한 커밋을 확인할 수 없습니다.",
            "ask_user": "작업 목록에서 직접 하신 부분은 어느 것인가요?",
        }
    return {
        **result, "decision": Decision.HOLD, "reason": "필수 요건 또는 본인 작업을 확인할 자료가 부족합니다.",
        "ask_user": "공고의 필수 요건과 직접 구현한 범위를 확인할 수 있는 커밋을 연결해 주세요.",
    }


def unconfirmed_commits(profile) -> bool:
    """프로필(services.profiles.Profile)에 등록한 커밋이 있는데 본인 작성자로 고른 커밋이 하나도 없다."""
    commits = [e for e in profile.evidence if e.kind == EvidenceKind.COMMIT]
    return bool(commits) and not any(e.author_id in profile.confirmed_author_ids for e in commits)


Hits = list[tuple[Evidence, list[tuple[str, str]]]]


def _term_hits(phrases: Sequence[str], personal_sources: Hits) -> Hits:
    terms = {normalized(term) for term in phrases}
    terms.discard("")
    hits = []
    for item, quotes in personal_sources:
        matching_quotes = [
            (location, quote) for location, quote in quotes
            if any(term in normalized(quote) for term in terms)
        ]
        if matching_quotes:
            hits.append((item, matching_quotes))
    return hits


def _model_hits(support: Support | None, personal_sources: Hits) -> Hits:
    """모델이 고른 인용 줄을 원문 위치(파일:줄)와 함께 돌려준다. 위치를 찾지 못한 줄은 인용하지 않는다."""
    if support is None:
        return []
    hits = []
    for item, quotes in personal_sources:
        wanted = {normalized(q.text) for q in support.quotes if q.evidence_id == item.evidence_id}
        located = []
        for location, block in quotes:
            # 커밋은 줄마다 위치가 있다. 위치를 나눌 수 없는 근거는 근거 전체의 위치를 쓴다
            located += [(location, line) for line in block.splitlines() if normalized(line) in wanted]
        if located:
            hits.append((item, list(dict.fromkeys(located))))
    return hits


def kept_matches(state: AgentState, personal_ids: Collection[str]) -> dict[str, RequirementMatch]:
    """공고 정정에서 다시 판단하지 않고 그대로 둘 요건별 마지막 판단(#115).

    정답지 decision_rule대로 이번 사건으로 바뀐 요건만 다시 판단한다. 바뀌지 않은 요건을 모델에 다시 물으면
    비용만 들고, 같은 입력에서도 상태가 흔들려 판단 변화 알림이 잘못 남는다.
    아래를 모두 만족할 때만 그대로 둔다. 하나라도 아니면 빈 값이라 지금처럼 전체를 판단한다.
    - 공고 사건이고 바뀐 요건 목록이 있다(목록이 없으면 무엇이 바뀌었는지 모른다)
    - matches를 만든 근거가 지금 근거와 같다(총괄의 fit_evidence_hash). done_evidence_hash는 요건이 그대로라
      이전 matches를 둔 사건에서도 새 근거로 바뀌므로 쓰지 않는다
    - 그 요건의 마지막 판단이 있고, 인용한 근거가 지금도 본인 근거다
    """
    event, changed = state["event"], state.get("changed_requirement_ids")
    basis = state.get("fit_evidence_hash")
    if event.type != EventType.POSTING_RECEIVED or not changed or not basis or basis != event.evidence_hash:
        return {}
    current = {r.requirement_id for r in state["posting"].requirements} - set(changed)
    personal = set(personal_ids)
    return {m.requirement_id: m for m in state.get("matches") or []
            if m.requirement_id in current and set(m.evidence_ids) <= personal}


def fit_agent(
    profiles: Profiles,
    *,
    llm=None,
    preferred_positions: Collection[str] = (),
    document_only_requirement_ids: Collection[str] = (),
    classify: Callable[[list[Requirement]], set[str]] | None = None,
) -> Agent:
    """총괄의 적합도 자리에 넣는 실제 구현. 요건별 근거는 모델이 찾는다(fit_search).

    사용자가 붙여넣은 제출용 포트폴리오 문서(kind=portfolio)는 프로필에서 읽어 documented_ids를 찾는 데만 넘긴다.
    본인 기록(kind=til)은 근거로 넘기고, fit_search가 정리된 곳을 찾을 때도 함께 본다.

    제출 자료처럼 문서만 갖추면 되는 요건은 classify(기본은 모델)가 가린다. 문서는 끝났고 연습은 안 한
    필수 요건만 묻는다. 그 밖의 요건은 답이 판단을 바꾸지 않으므로 모델을 부르지 않는다(S05).
    """
    if classify is None:
        classify = lambda requirements: document_only_ids(requirements, llm)  # noqa: E731

    def run(state: AgentState) -> AgentState:
        event = state["event"]
        profile = profiles.get(event.session_id, event.user_id)
        documents = [e for e in profile.evidence if e.kind == EvidenceKind.PORTFOLIO]
        personal_ids = [e.evidence_id for e in state.get("evidence", [])
                        if e.author_id and e.author_id in profile.confirmed_author_ids
                        and e.kind in (EvidenceKind.COMMIT, EvidenceKind.TIL)]
        authors = sorted(set(profile.confirmed_author_ids))
        kept = kept_matches(state, personal_ids) if state.get("fit_author_ids") == authors else {}
        searched = False

        def find(personal: list[Evidence]) -> dict[str, Support]:
            nonlocal searched
            searched = True
            asked = [r for r in state["posting"].requirements if r.requirement_id not in kept]
            found = find_support(asked, personal, llm, documents)
            return {s.match.requirement_id: s for s in found}

        result = reassess(
            state,
            preferred_positions=preferred_positions,
            verified_author_ids=profile.confirmed_author_ids,
            unconfirmed_commits=unconfirmed_commits(profile),
            requirement_terms={},
            document_only_requirement_ids=document_only_requirement_ids,
            find=find,
            classify=classify,
            kept_matches=kept,
        )
        if searched:
            result["fit_author_ids"] = authors
        return result

    return run


def reassessment_agent(
    profiles: Profiles,
    requirement_terms: Mapping[str, Sequence[str]],
    *,
    preferred_positions: Collection[str] = (),
    document_only_requirement_ids: Collection[str] = (),
) -> Agent:
    """총괄의 적합도 자리에 넣는다. 본인 작성자는 사용자가 고른 목록에서 읽는다.

    이번에 추가된 근거는 사건의 evidence_ids로 안다. 같은 근거를 다시 보낸 사건은 총괄이 먼저 거른다.
    검색어 표로 찾는 예전 방식이다. 실제 연결은 모델로 찾는 fit_agent를 쓴다. 이 함수는 정답지 회귀 테스트에 남긴다.
    """
    def run(state: AgentState) -> AgentState:
        event = state["event"]
        profile = profiles.get(event.session_id, event.user_id)
        return reassess(
            state,
            preferred_positions=preferred_positions,
            verified_author_ids=profile.confirmed_author_ids,
            unconfirmed_commits=unconfirmed_commits(profile),
            requirement_terms=requirement_terms,
            document_only_requirement_ids=document_only_requirement_ids,
        )

    return run
