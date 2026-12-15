import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import httpx

from backend.app.agents.posting_extract import ExtractionError
from backend.app.services.greenhouse_sync import MissingPostingBody, initialize, sync_posting
from backend.app.tools.greenhouse import GreenhousePosting, list_postings
from contracts import Posting, Requirement

ROW = {
    "id": 10, "title": "Analyst", "company_name": "Example",
    "absolute_url": "https://job-boards.greenhouse.io/example/jobs/10",
    "content": "&lt;h2&gt;필수&lt;/h2&gt;&lt;ul&gt;&lt;li&gt;SQL &amp;amp; Python&lt;/li&gt;&lt;/ul&gt;",
    "updated_at": "2026-12-14T10:00:00-08:00",
}
YESTERDAY = datetime(2026, 12, 14, tzinfo=timezone.utc)
TODAY = datetime(2026, 12, 15, tzinfo=timezone.utc)
SOURCE = GreenhousePosting("example", 10, "Example", "Analyst", ROW["absolute_url"],
                           "SQL & Python", None, YESTERDAY)
REQ = Requirement(requirement_id="sql", text="SQL & Python", level="required")


class GreenhouseSourceTest(unittest.TestCase):
    def test_fetch_list_and_detail_decode_body(self):
        def respond(request):
            self.assertEqual(request.url.host, "boards-api.greenhouse.io")
            return httpx.Response(200, json=ROW if request.url.path.endswith("/10") else {"jobs": [ROW]})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            for job_id in (None, 10):
                with self.subTest(job_id=job_id):
                    posting, = list_postings(client, "EXAMPLE", job_id)
                    self.assertEqual(posting.posting_id, "greenhouse-example-10")
                    self.assertEqual(posting.raw_text, "필수\nSQL & Python")
                    self.assertEqual(posting.url, ROW["absolute_url"])

    def test_reject_invalid_board(self):
        transport = Mock(side_effect=AssertionError("요청하면 안 된다"))
        with httpx.Client(transport=httpx.MockTransport(transport)) as client:
            with self.assertRaises(ValueError):
                list_postings(client, "example/jobs")
        transport.assert_not_called()


class GreenhouseSyncTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        initialize(self.db)
        self.extract = Mock(return_value=[REQ])

    def test_repeated_job_keeps_version_across_connections(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "postings.sqlite"
            with closing(sqlite3.connect(path)) as db:
                initialize(db)
                self.assertEqual(sync_posting(db, SOURCE, self.extract).version, 1)
            with closing(sqlite3.connect(path)) as db:
                self.assertIsNone(sync_posting(db, replace(SOURCE, updated_at=TODAY), self.extract))
        self.extract.assert_called_once_with(SOURCE.raw_text, [])

    def test_changed_body_passes_previous_requirements_and_stale_is_skipped(self):
        sync_posting(self.db, SOURCE, self.extract)
        changed = replace(SOURCE, raw_text="SQL & Python\nGit 사용 경험", updated_at=TODAY)
        result = sync_posting(self.db, changed, self.extract)
        self.assertEqual(result.version, 2)
        self.extract.assert_called_with(changed.raw_text, [REQ])
        self.assertIsNone(sync_posting(self.db, SOURCE, self.extract))
        self.assertEqual(self.extract.call_count, 2)

    def test_metadata_change_gets_new_version_without_model_call(self):
        sync_posting(self.db, SOURCE, self.extract)
        result = sync_posting(self.db, replace(SOURCE, deadline=TODAY), self.extract)
        self.assertEqual((result.version, result.deadline, result.requirements), (2, TODAY, [REQ]))
        self.extract.assert_called_once()

    def test_empty_body_and_failed_extraction_keep_previous_version(self):
        sync_posting(self.db, SOURCE, self.extract)
        with self.assertRaises(MissingPostingBody):
            sync_posting(self.db, replace(SOURCE, raw_text=""), self.extract)
        changed = replace(SOURCE, raw_text="SQL & Python\nGit 사용 경험")
        with self.assertRaises(ExtractionError):
            sync_posting(self.db, changed, Mock(side_effect=ExtractionError("실패")))
        raw, = self.db.execute("SELECT posting_json FROM greenhouse_postings").fetchone()
        self.assertEqual(Posting.model_validate_json(raw).version, 1)
        self.assertEqual(sync_posting(self.db, changed, self.extract).version, 2)
