"""공개 채용 보드를 한 번 확인하고 신규·변경 공고를 저장한다.

python -m backend.app.services.greenhouse_sync moloco [--job-id ID]
"""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg
from psycopg.types.json import Jsonb

from backend.app.agents.posting_extract import ExtractionError, _load_env, extract_requirements
from backend.app.tools.greenhouse import GreenhousePosting, list_postings
from contracts import Posting, Requirement

Extract = Callable[[str, list[Requirement]], list[Requirement]]
Database = sqlite3.Connection | psycopg.Connection


class MissingPostingBody(ValueError):
    """본문이 없는 응답으로 기존 공고를 덮어쓰지 않는다."""


def initialize(db: sqlite3.Connection) -> None:
    """로컬 검증용 SQLite 파일을 초기화한다. PostgreSQL은 마이그레이션으로 만든다."""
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


@contextmanager
def _posting_transaction(db: Database, posting_id: str):
    if isinstance(db, sqlite3.Connection):
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db.execute, "greenhouse_postings", "?"
    else:
        with db.transaction():
            # 아직 행이 없는 최초 수집도 같은 공고 ID를 기준으로 직렬화한다.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 38))", (posting_id,))
            yield db.execute, "proofit_private.greenhouse_postings", "%s"


def sync_posting(db: Database, source: GreenhousePosting,
                 extract: Extract = extract_requirements) -> Posting | None:
    """새 버전을 반환한다. 같거나 오래된 응답은 None이고 이전 성공 결과는 그대로다."""
    if not source.raw_text:
        raise MissingPostingBody("공고 본문이 비어 있습니다.")
    fingerprint, updated_at = _fingerprint(source), _utc(source.updated_at)
    local = isinstance(db, sqlite3.Connection)
    with _posting_transaction(db, source.posting_id) as (execute, table, param):
        row = execute(
            f"SELECT posting_json, fingerprint, source_updated_at, source_url FROM {table} WHERE posting_id = {param}",
            (source.posting_id,),
        ).fetchone()
        if row:
            previous_json, previous_hash, previous_updated, previous_url = row
            if isinstance(previous_updated, datetime):
                previous_updated = _utc(previous_updated)
            if previous_updated and updated_at and updated_at < previous_updated:
                return None
            updated_at = updated_at or previous_updated
            if fingerprint == previous_hash:
                if previous_url == source.url and previous_updated == updated_at:
                    return None
                execute(f"UPDATE {table} SET source_url = {param}, source_updated_at = {param} "
                        f"WHERE posting_id = {param}", (source.url, updated_at, source.posting_id))
                return None
            previous = (Posting.model_validate_json(previous_json) if local
                        else Posting.model_validate(previous_json))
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
        placeholders = ", ".join([param] * 5)
        payload = posting.model_dump_json() if local else Jsonb(posting.model_dump(mode="json"))
        execute(f"""INSERT INTO {table} (posting_id, source_url, source_updated_at, fingerprint, posting_json)
            VALUES ({placeholders})
            ON CONFLICT(posting_id) DO UPDATE SET source_url = excluded.source_url,
                source_updated_at = excluded.source_updated_at, fingerprint = excluded.fingerprint,
                posting_json = excluded.posting_json""",
                (source.posting_id, source.url, updated_at, fingerprint, payload))
        return posting


def _sync_sources(db: Database, sources: list[GreenhousePosting]) -> int:
    changed = failed = 0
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
    print(f"공고 {len(sources)}건 · 신규·변경 {changed}건 · 건너뜀 {len(sources) - changed - failed}건 · 실패 {failed}건")
    return int(bool(failed))


def main() -> int:
    parser = argparse.ArgumentParser(description="Greenhouse 공개 채용 공고를 한 번 수집합니다.")
    parser.add_argument("board", help="기업 보드 이름 (예: moloco)")
    parser.add_argument("--job-id", type=int, help="이 공고 하나만 확인")
    parser.add_argument("--db", type=Path, help="로컬 검증용 SQLite 파일. 생략하면 DATABASE_URL 사용")
    args = parser.parse_args()
    _load_env()
    database_url = os.environ.get("DATABASE_URL")
    if args.db is None and not database_url:
        parser.error("Supabase PostgreSQL 연결 주소를 DATABASE_URL에 설정하세요.")
    try:
        with httpx.Client(timeout=15) as client:
            sources = list_postings(client, args.board, args.job_id)
    except (httpx.HTTPError, KeyError, ValueError) as error:
        parser.exit(1, f"Greenhouse 조회 실패: {error}\n")
    if args.db is not None:
        with closing(sqlite3.connect(args.db, timeout=60)) as db:
            initialize(db)
            return _sync_sources(db, sources)
    try:
        with psycopg.connect(database_url, autocommit=True, prepare_threshold=None, connect_timeout=10) as db:
            return _sync_sources(db, sources)
    except psycopg.errors.UndefinedTable:
        parser.exit(1, "Greenhouse 저장 테이블이 없습니다. Supabase 마이그레이션을 먼저 적용하세요.\n")
    except psycopg.Error as error:
        parser.exit(1, f"Supabase 저장 실패 ({type(error).__name__}). 연결 설정과 권한을 확인하세요.\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
