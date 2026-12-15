"""근거를 검색 단위(청크)로 나눈다.

- 커밋: 커밋 메시지 하나, 바뀐 파일마다 하나. 위치 문자열(커밋 메시지, 파일:줄 범위)에서 파일별 줄 수를 읽는다.
  파일 줄 수의 합이 원문 줄 수 이상이라 커밋 메시지가 1줄도 남지 않으면 나누지 않고 커밋 전체를 한 청크로 둔다.
  커밋 메시지의 줄 수는 따로 남지 않아서, 위치의 줄 수가 실제와 달라도 메시지가 남으면 몇 줄 밀려 나뉠 수 있다.
  인용은 근거 원문과 대조하고 청크 위치는 모델에게 보이지 않으므로, 밀려도 검색 단위만 달라진다
- TIL·포트폴리오 같은 글: 빈 줄이나 제목(#)에서 문단을 나눈다. 긴 문단은 MAX_LINES줄씩 자른다

청크의 줄은 근거 원문의 줄 그대로다. 인용 확인은 지금처럼 근거 원문과 대조한다.
"""
import re
from dataclasses import dataclass

from contracts import Evidence, EvidenceKind

MAX_LINES = 12  # 글 청크 하나의 최대 줄 수
RANGE = re.compile(r"(\d+)(?:-(\d+))?")


@dataclass(frozen=True)
class Chunk:
    evidence_id: str
    version: str
    kind: EvidenceKind
    title: str
    location: str  # 이 청크의 원문 위치. 예: 커밋 메시지, src/data/chunk.py:6-8, 문단 2
    lines: tuple[str, ...]

    @property
    def text(self) -> str:
        """검색에 쓰는 글. 제목은 원문이 아니지만 무엇에 관한 청크인지 알려 주므로 함께 넣는다."""
        return "\n".join([self.title, *self.lines])


def _line_count(ranges: str) -> int | None:
    """6,74 → 2, 3-5,9 → 4. 형식이 다르면 None."""
    total = 0
    for part in ranges.split(","):
        if not (match := RANGE.fullmatch(part.strip())):
            return None
        start, end = int(match[1]), int(match[2] or match[1])
        if end < start:
            return None
        total += end - start + 1
    return total


def _commit_parts(item: Evidence, lines: list[str]) -> list[tuple[str, list[str]]] | None:
    """[(위치, 줄)]. 위치 문자열과 줄 수가 맞지 않으면 None."""
    parts = [p.strip() for p in item.location.split(", ")]
    if not parts or parts[0] != "커밋 메시지":
        return None
    files = []
    for part in parts[1:]:
        path, _, ranges = part.rpartition(":")
        if not path or (count := _line_count(ranges)) is None:
            return None
        files.append((part, count))
    message = len(lines) - sum(count for _, count in files)
    if message < 1:
        return None
    result, start = [("커밋 메시지", lines[:message])], message
    for location, count in files:
        result.append((location, lines[start:start + count]))
        start += count
    return result


def _paragraphs(excerpt: str) -> list[list[str]]:
    paragraphs: list[list[str]] = [[]]
    for line in excerpt.splitlines():
        if not line.strip():
            paragraphs.append([])
            continue
        if line.lstrip().startswith("#") and paragraphs[-1]:
            paragraphs.append([])
        paragraphs[-1].append(line)
    return [p[i:i + MAX_LINES] for p in paragraphs if p for i in range(0, len(p), MAX_LINES)]


def split(item: Evidence) -> list[Chunk]:
    lines = [line for line in item.excerpt.splitlines() if line.strip()]
    if not lines:
        return []
    if item.kind == EvidenceKind.COMMIT:
        parts = _commit_parts(item, lines) or [(item.location, lines)]
    else:
        paragraphs = _paragraphs(item.excerpt)
        parts = [(f"{item.location}, 문단 {n}" if len(paragraphs) > 1 else item.location, p)
                 for n, p in enumerate(paragraphs, 1)]
    return [Chunk(item.evidence_id, item.version, item.kind, item.title, location, tuple(part))
            for location, part in parts if part]
