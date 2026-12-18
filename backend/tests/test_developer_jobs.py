import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from backend.app.services.developer_jobs import BOARDS, eligible
from backend.app.services.greenhouse_watch import collect
from backend.app.tools.greenhouse import GreenhousePosting
from backend.tests import test_db

JOB = GreenhousePosting("daangn", 1, "당근", "Software Engineer, Backend (인턴)",
                        "https://example.org/job", "Python", None, None, "Seoul, South Korea")


class FilterTest(unittest.TestCase):
    def test_management_and_planning_titles_are_excluded(self):
        for title in ("게임 개발 PD", "앱 개발 매니저", "게임 개발 팀장", "서비스 기획 (게임 개발)"):
            self.assertFalse(eligible(replace(JOB, title=title)), title)

    def test_facility_titles_are_excluded(self):
        for title in ("Engineer, Data Center Operations", "Physical Security Engineer",
                      "Data Center Infrastructure Engineer", "Facility Engineer", "Data Centre Engineer",
                      "데이터센터 인프라 엔지니어", "시설 보안 엔지니어"):
            self.assertFalse(eligible(replace(JOB, title=title)), title)
        for title in ("Data Analytics Engineer", "Software Engineer, Data", "Security Engineer - 인프라"):
            self.assertTrue(eligible(replace(JOB, title=title)), title)

    def test_engineer_titles_pass(self):
        for title in ("Engineer, Backend", "Security Engineer", "QA Engineer", "Infrastructure Engineer",
                      "Product Engineer", "보안 엔지니어", "인프라 엔지니어", "QA 엔지니어"):
            self.assertTrue(eligible(replace(JOB, title=title)), title)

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

    def run_collect(self, boards_sources, fresh=None, boards=BOARDS):
        from backend.app.services.greenhouse_sync import sync_posting

        with patch("backend.app.services.greenhouse_watch.list_postings",
                   side_effect=lambda client, board: boards_sources.get(board, [])) as fetch, \
                patch("backend.app.services.greenhouse_watch.sync_posting",
                      side_effect=lambda db, source: sync_posting(db, source, lambda *_: [])):
            self.assertEqual(collect(test_db.URL, None, list(boards), fresh), 0)
        return {call.args[1] for call in fetch.call_args_list}

    def stored(self):
        with test_db.POOL.connection() as conn:
            return {row["posting_id"]: row["posting_json"]
                    for row in conn.execute("select posting_id, posting_json from greenhouse_postings")}

    def test_saved_posting_keeps_updating_even_when_closed_or_out_of_scope(self):
        """#110 리뷰: 마감이 과거로 당겨진 저장 공고도 DB에 반영돼야 승인이 실제 마감일로 판단한다.

        다섯 보드 밖이나 직무 필터에서 빠진 저장 공고도 계속 갱신한다. 새 공고만 필터와 마감을 적용한다.
        """
        test_db.setUpModule()
        self.addCleanup(test_db.tearDownModule)
        future, past = datetime.now(timezone.utc) + timedelta(days=10), datetime.now(timezone.utc) - timedelta(days=1)
        saved = replace(JOB, deadline=future)
        outside = replace(JOB, board="forourclimate", job_id=7, location="Tokyo", deadline=future)
        self.run_collect({JOB.board: [saved]})
        from backend.app.services.greenhouse_sync import sync_posting
        with test_db.POOL.connection() as conn:
            sync_posting(conn, outside, lambda *_: [])  # 예전 범위에서 저장된 공고
        self.assertEqual(set(self.stored()), {saved.posting_id, outside.posting_id})

        fresh = []
        fetched = self.run_collect({
            JOB.board: [replace(saved, deadline=past, title="Product Designer"),  # 마감 당김 + 필터 밖으로 바뀜
                        replace(JOB, job_id=8, deadline=past)],                    # 이미 마감된 새 공고
            "forourclimate": [replace(outside, raw_text="Python, Go")],
        }, fresh)
        self.assertIn("forourclimate", fetched)
        rows = self.stored()
        self.assertEqual(set(rows), {saved.posting_id, outside.posting_id})
        self.assertEqual(datetime.fromisoformat(rows[saved.posting_id]["deadline"]), past)
        self.assertEqual(rows[saved.posting_id]["version"], 2)
        self.assertEqual((rows[outside.posting_id]["version"], rows[outside.posting_id]["raw_text"]), (2, "Python, Go"))
        # 갱신은 하지만 필터 밖 공고는 맞춤 추천 후보(fresh)에 들어가지 않는다
        self.assertEqual(fresh, [])

    def test_fresh_has_eligible_postings_and_unknown_board_is_warned(self):
        test_db.setUpModule()
        self.addCleanup(test_db.tearDownModule)
        fresh = []
        with self.assertLogs("backend.app.services.greenhouse_watch", "WARNING") as logs:
            fetched = self.run_collect({JOB.board: [JOB, replace(JOB, job_id=2, title="게임 개발 PD")],
                                        "forourclimate": [replace(JOB, board="forourclimate", job_id=3)]},
                                       fresh, boards=[*BOARDS, "ForOurClimate"])
        self.assertNotIn("forourclimate", fetched)
        self.assertIn("forourclimate", logs.output[0])
        self.assertEqual([source.posting_id for source in fresh], [JOB.posting_id])
