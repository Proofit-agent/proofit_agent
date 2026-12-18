import unittest
from dataclasses import replace
from unittest.mock import patch

from backend.app.services.developer_jobs import BOARDS, eligible
from backend.app.services.greenhouse_watch import collect
from backend.app.tools.greenhouse import GreenhousePosting
from backend.tests import test_db

JOB = GreenhousePosting("daangn", 1, "당근", "Software Engineer, Backend (인턴)",
                        "https://example.org/job", "Python", None, None, "Seoul, South Korea")


class FilterTest(unittest.TestCase):
    def test_roles_and_locations(self):
        for title in ("백엔드 개발자", "AI Agent Engineer, Intern", "Staff Software Engineer",
                      "[Studio Support Div.] Sr. Client Engineer", "ML Infrastructure Engineer"):
            self.assertTrue(eligible(replace(JOB, title=title, location="판교")), title)
        for title in ("설비 엔지니어", "Expression of Interest: Software Engineer", "사업개발",
                      "Product Designer", "Technical Support Engineer", "Manager, Backend Engineering"):
            self.assertFalse(eligible(replace(JOB, title=title)), title)
        for location in ("", "Tokyo", "North Korea", "Remote"):
            self.assertFalse(eligible(replace(JOB, location=location)))


@unittest.skipUnless(test_db.URL and test_db.LOCAL, "로컬 PostgreSQL 필요")
class CollectionTest(unittest.TestCase):
    def test_new_unchanged_and_changed(self):
        test_db.setUpModule()
        self.addCleanup(test_db.tearDownModule)
        sources = [JOB, replace(JOB, job_id=2, location="Tokyo"), replace(JOB, job_id=3, title="Sales")]
        with patch("backend.app.services.greenhouse_watch.list_postings",
                   side_effect=lambda client, board: sources if board == JOB.board else []) as fetch, \
                patch("backend.app.services.greenhouse_watch.sync_posting") as sync:
            from backend.app.services.greenhouse_sync import sync_posting

            sync.side_effect = lambda db, source: sync_posting(db, source, lambda *_: [])
            for _ in range(2):
                self.assertEqual(collect(test_db.URL, None, list(BOARDS)), 0)
            self.assertEqual(sync.call_count, 2)
            self.assertEqual({call.args[1] for call in fetch.call_args_list}, set(BOARDS))
            sources[0] = replace(JOB, raw_text="Python, SQL")
            self.assertEqual(collect(test_db.URL, None, list(BOARDS)), 0)
            self.assertEqual(sync.call_count, 3)
        with test_db.POOL.connection() as conn:
            row, = conn.execute("select posting_json from greenhouse_postings").fetchall()
        self.assertEqual(row["posting_json"]["version"], 2)
