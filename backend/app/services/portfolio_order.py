"""공고에 맞춘 작업물 순서. 저장소와 등록한 링크·파일을 이미 저장된 적합도 결과로 줄 세운다. 모델은 부르지 않는다.

1. 커밋·PR로 확인된 요건이 있는 작업물이 본인 진술만 있는 작업물보다 앞이다
2. 필수 > 우대 > 사용 기술, 확인됨 > 일부 확인 순으로 가장 센 요건부터 견주고, 같으면 보여 주는 요건이 많은 쪽이 앞이다
3. 제안 문구가 앞세우라고 한 작업물(first)은 맨 앞에 둔다. 순서와 문구가 서로 다른 말을 하지 않게 한다
4. 맞는 요건이 없는 작업물은 뒤에 둔다
5. 적합도를 판단한 뒤에 추가된 근거(new)는 맞는 요건이 없는 것과 구분한다
"""
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from contracts import Evidence, EvidenceKind, MatchStatus, Posting, RequirementLevel, RequirementMatch

_LEVEL = {RequirementLevel.REQUIRED: 0, RequirementLevel.PREFERRED: 1, RequirementLevel.TECH: 2}
_STATUS = {MatchStatus.CONFIRMED: 0, MatchStatus.PARTIAL: 1, MatchStatus.SELF_REPORTED: 2}
_END = (9, 9, 9)  # 앞의 요건이 모두 같으면 요건이 더 많은 쪽이 앞에 온다


@dataclass(frozen=True)
class Work:
    title: str
    kind: str  # github, material
    requirements: list[tuple[str, MatchStatus]]
    compared: bool = True  # 거짓이면 아직 공고와 비교하지 않은 근거가 있다


def _group(item: Evidence) -> tuple[str, str]:
    """커밋은 저장소로 묶고(근거 ID가 저장소@SHA다), 링크와 파일은 하나씩 센다."""
    if item.kind == EvidenceKind.TIL:
        return "material", item.evidence_id
    return "github", item.evidence_id.rpartition("@")[0] or item.evidence_id


def work_order(posting: Posting, matches: list[RequirementMatch], evidence: Iterable[Evidence],
               first: Collection[str] = (), new: Collection[str] = ()) -> list[Work]:
    """evidence는 본인 근거만 넘긴다. first는 앞세울 작업물 제안이 인용한 근거 ID다.

    new는 저장된 판단에 쓰지 않은 근거 ID다. 내용이 바뀐 근거도 들어가며, 이전 내용으로 한 판정은 붙이지 않는다.
    """
    items = {e.evidence_id: e for e in evidence}
    levels = {r.requirement_id: r.level for r in posting.requirements}
    found: dict[tuple[str, str], dict[str, MatchStatus]] = {_group(e): {} for e in items.values()}
    for match in matches:
        for item in (items[i] for i in match.evidence_ids if i in items and i not in new):
            # 링크와 파일은 본인 진술이다. 같은 요건을 커밋이 증명해도 자료까지 확인된 것은 아니다
            status = MatchStatus.SELF_REPORTED if item.kind == EvidenceKind.TIL else match.status
            if status in _STATUS:
                found[_group(item)][match.requirement_id] = status
    waiting = {_group(items[i]) for i in new if i in items}
    lead = {_group(items[i]) for i in first if i in items and items[i].kind != EvidenceKind.TIL}

    def key(requirement: tuple[str, MatchStatus]) -> tuple[int, int, int]:
        requirement_id, status = requirement
        return status == MatchStatus.SELF_REPORTED, _LEVEL[levels[requirement_id]], _STATUS[status]

    works = [(group, sorted(shown.items(), key=key)) for group, shown in found.items()]
    works.sort(key=lambda w: (w[0] not in lead, [*map(key, w[1]), _END]))
    return [Work(items[name].title if kind == "material" else name, kind, shown,
                 (kind, name) not in waiting) for (kind, name), shown in works]
