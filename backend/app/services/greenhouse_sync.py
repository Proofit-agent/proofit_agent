"""공개 채용 보드를 한 번 확인하고 신규·변경 공고를 저장한다.

python -m backend.app.services.greenhouse_sync moloco --db PATH [--job-id ID]
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import httpx

from backend.app.agents.posting_extract import ExtractionError, _load_env, extract_requirements
from backend.app.tools.greenhouse import GreenhousePosting, list_postings
from contracts import Posting, Requirement

Extract = Callable[[str, list[Requirement]], list[Requirement]]


class MissingPostingBody(ValueError):
    """본문이 없는 응답으로 기존 공고를 덮어쓰지 않는다."""


def initialize(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS greenhouse_postings (
        posting_id TEXT PRIMARY KEY,
        source_url TEXT NOT NULL,
        source_updated_at TEXT,
        fingerprint TEXT NOT NULL,
        posting_json TEXT NOT NULL
    )""")


def _utc(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value else None


def _fingerprint(source: GreenhousePosting) -> str:
    fields = [source.company, source.title, source.raw_text, _utc(source.deadline)]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode("utf-8")).hexdigest()


def sync_posting(db: sqlite3.Connection, source: GreenhousePosting,
                 extract: Extract = extract_requirements) -> Posting | None:
    """새 버전을 반환한다. 같거나 오래된 응답은 None이고 이전 성공 결과는 그대로다."""
    if not source.raw_text:
        raise MissingPostingBody("공고 본문이 비어 있습니다.")
    fingerprint, updated_at = _fingerprint(source), _utc(source.updated_at)
    with db:
        # 두 수집 명령이 동시에 떠도 같은 공고를 두 번 분석하지 않도록 읽기 전에 잠근다.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT posting_json, fingerprint, source_updated_at FROM greenhouse_postings WHERE posting_id = ?",
            (source.posting_id,),
        ).fetchone()
        if row:
            previous_json, previous_hash, previous_updated = row
            if previous_updated and updated_at and updated_at < previous_updated:
                return None
            updated_at = updated_at or previous_updated
            if fingerprint == previous_hash:
                db.execute("UPDATE greenhouse_postings SET source_url = ?, source_updated_at = ? WHERE posting_id = ?",
                           (source.url, updated_at, source.posting_id))
                return None
            previous = Posting.model_validate_json(previous_json)
        else:
            previous = None
        previous_requirements = previous.requirements if previous else []
        requirements = (previous_requirements if previous and previous.raw_text == source.raw_text
                        else extract(source.raw_text, previous_requirements))
        posting = Posting(
            posting_id=source.posting_id, version=previous.version + 1 if previous else 1,
            company=source.company, position=source.title, deadline=source.deadline, raw_text=source.raw_text,
            requirements=requirements,
        )
        db.execute("""INSERT INTO greenhouse_postings VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(posting_id) DO UPDATE SET source_url = excluded.source_url,
                source_updated_at = excluded.source_updated_at, fingerprint = excluded.fingerprint,
                posting_json = excluded.posting_json""",
                   (source.posting_id, source.url, updated_at, fingerprint, posting.model_dump_json()))
        return posting


def main() -> int:
    parser = argparse.ArgumentParser(description="Greenhouse 공개 채용 공고를 한 번 수집합니다.")
    parser.add_argument("board", help="기업 보드 이름 (예: moloco)")
    parser.add_argument("--job-id", type=int, help="이 공고 하나만 확인")
    parser.add_argument("--db", required=True, type=Path, help="수집 상태를 저장할 SQLite 파일")
    args = parser.parse_args()
    _load_env()
    try:
        with httpx.Client(timeout=15) as client:
            sources = list_postings(client, args.board, args.job_id)
    except (httpx.HTTPError, KeyError, ValueError) as error:
        parser.exit(1, f"Greenhouse 조회 실패: {error}\n")
    changed = failed = 0
    db = sqlite3.connect(args.db, timeout=60)
    try:
        initialize(db)
        for source in sources:
            try:
                posting = sync_posting(db, source)
            except (ExtractionError, MissingPostingBody) as error:
                failed += 1
                print(f"{source.posting_id} 처리 실패: {error}", file=sys.stderr)
                continue
            if posting:
                changed += 1
                print(f"{posting.posting_id} v{posting.version}: {posting.position} ({len(posting.requirements)}개 요건)")
                print(source.url)
    finally:
        db.close()
    print(f"공고 {len(sources)}건 · 신규·변경 {changed}건 · 건너뜀 {len(sources) - changed - failed}건 · 실패 {failed}건")
    return int(bool(failed))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
