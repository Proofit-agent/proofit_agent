"""Compare the requirements of two versions of the same posting."""

from unicodedata import normalize

from contracts import Posting, Requirement, RequirementLevel


def _comparison_key(requirement: Requirement) -> tuple[RequirementLevel, str]:
    text = " ".join(normalize("NFKC", requirement.text).split())
    return requirement.level, text


def changed_requirement_ids(previous: Posting | None, current: Posting) -> list[str]:
    """Return changed IDs in current order, followed by removed IDs in prior order."""
    if previous is None:
        return [requirement.requirement_id for requirement in current.requirements]
    if current.version < previous.version:
        return []

    before = {requirement.requirement_id: _comparison_key(requirement) for requirement in previous.requirements}
    after = {requirement.requirement_id: _comparison_key(requirement) for requirement in current.requirements}
    changed = [requirement_id for requirement_id, key in after.items() if before.get(requirement_id) != key]
    removed = [requirement_id for requirement_id in before if requirement_id not in after]
    return changed + removed
