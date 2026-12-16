"""공개 Greenhouse 채용 보드에서 공고 원문을 읽는다."""
import re
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx

API = "https://boards-api.greenhouse.io/v1/boards"
BLOCKS = {"p", "li", "div", "section", "article", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6"}
HIDDEN = {"script", "style"}


class _PostingText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in HIDDEN:
            self.hidden += 1
        elif not self.hidden and (tag in BLOCKS or tag == "br"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in HIDDEN:
            self.hidden = max(self.hidden - 1, 0)
        elif not self.hidden and tag in BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _plain_text(content: str) -> str:
    parser = _PostingText()
    parser.feed(unescape(content))
    parser.close()
    return "\n".join(" ".join(line.split()) for line in "".join(parser.parts).splitlines() if line.strip())


@dataclass(frozen=True)
class GreenhousePosting:
    board: str
    job_id: int
    company: str
    title: str
    url: str
    raw_text: str
    deadline: datetime | None
    updated_at: datetime | None
    location: str = ""
    seniority: str = ""
    employment: str = ""

    @property
    def posting_id(self) -> str:
        return f"greenhouse-{self.board}-{self.job_id}"


def _timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("Greenhouse 시각에 시간대가 없습니다.")
    return result


def list_postings(client: httpx.Client, board: str, job_id: int | None = None) -> list[GreenhousePosting]:
    board = board.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]+", board) or (job_id is not None and job_id < 1):
        raise ValueError("유효한 Greenhouse 보드 이름과 공고 번호를 입력하세요.")
    response = client.get(f"{API}/{board}/jobs/{job_id}" if job_id is not None else f"{API}/{board}/jobs",
                          params=None if job_id is not None else {"content": "true"}, follow_redirects=False)
    response.raise_for_status()
    data = response.json()
    rows = [data] if job_id is not None else data["jobs"]
    postings = []
    for row in rows:
        url = urlsplit(row["absolute_url"])
        if url.scheme not in ("https", "http") or not url.hostname:
            raise ValueError("Greenhouse 공고의 원본 URL이 올바르지 않습니다.")
        fields = {item["name"].strip().casefold(): item["value"].strip()
                  for item in row.get("metadata") or []
                  if isinstance(item, dict) and isinstance(item.get("name"), str)
                  and isinstance(item.get("value"), str)}
        postings.append(GreenhousePosting(
            board, int(row["id"]), row.get("company_name") or board, row["title"], row["absolute_url"],
            _plain_text(row.get("content") or ""), _timestamp(row.get("application_deadline")),
            _timestamp(row.get("updated_at")),
            (row.get("location") or {}).get("name") or "",
            fields.get("seniority") or fields.get("experience level", ""),
            fields.get("employment type") or fields.get("job type", ""),
        ))
    return postings
