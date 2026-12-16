import unittest
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import Mock

import httpx

from backend.app.services.greenhouse_sync import sync_posting
from backend.app.services.profiles import MemoryProfiles, PostgresProfiles, Profile
from backend.app.services.recommendations import Filters, _Pick, _Picks, recommend, recommend_all
from backend.app.tools.greenhouse import list_postings
from backend.tests import test_db
from backend.tests.test_fit_search import FakeModel, answer, evidence, item, review
from contracts import Decision, Posting, Requirement

LINE = "브랜드 마케팅에서 설문 분석 업무를 하고 싶습니다."
DOC = evidence("doc", LINE, "portfolio")
ROW = {"id": 42, "company_name": "Example", "title": "Brand Marketing",
       "location": {"name": "Seoul, Korea"}, "content": "설문 분석",
       "metadata": [{"name": "Employment Type", "value": "Full-time"},
                    {"name": "Experience Level", "value": "Junior"}],
       "absolute_url": "https://job-boards.greenhouse.io/example/jobs/42"}
NOW = datetime.now(timezone.utc)


class RecommendationTest(unittest.TestCase):
    def setUp(self):
        def respond(request):
            return httpx.Response(200, json={"jobs": [ROW]})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            self.source, = list_postings(client, "example")
        self.job = Posting(posting_id=self.source.posting_id, version=1, company="Example",
                           position=ROW["title"], raw_text="설문 분석",
                           requirements=[Requirement(requirement_id="survey", text="설문 분석", level="required")])
        self.profiles = MemoryProfiles()
        self.profiles.put("s", "a", Profile(evidence=[DOC], confirmed_author_ids=["me"]))
        self.model = Mock()
        self.invoke = self.model.with_structured_output.return_value.invoke
        self.pick = _Pick(posting_id=self.job.posting_id, portfolio_line=LINE, requirement_id="survey")
        self.invoke.return_value = _Picks(items=[self.pick, self.pick])

    def run_for(self, user="a", session="s", catalog=None, saved=(), **kwargs):
        return recommend(self.profiles, session, user,
                         [(self.source, self.job)] if catalog is None else catalog,
                         checked_at=NOW, saved_ids=saved, llm=self.model, **kwargs)

    def test_portfolio_alone_is_direction_not_proof(self):
        filters = Filters(("marketing",), ("SEOUL",), ("Junior",), ("full-time",))
        result, = self.run_for(filters=filters)
        self.assertEqual((result.source_url, result.checked_at), (ROW["absolute_url"], NOW))
        self.assertEqual(result.portfolio_line, LINE)
        self.assertEqual(result.fit["decision"], Decision.HOLD)
        self.assertEqual(result.fit["citations"], [])

    def test_no_document_or_different_session(self):
        self.profiles.put("s", "b", Profile(evidence=[evidence("note", LINE, "til")]))
        self.assertEqual(self.run_for(user="b"), [])
        self.assertEqual(self.run_for(session="other"), [])
        self.model.with_structured_output.assert_not_called()

    def test_filters_before_model(self):
        for filters in [Filters(positions=("art",)), Filters(locations=("Busan",)),
                        Filters(seniority=("Senior",)), Filters(employment=("Intern",))]:
            self.assertEqual(self.run_for(filters=filters), [])
        self.assertEqual(self.run_for(saved=[self.job.posting_id]), [])
        self.assertEqual(self.run_for(seen=[(self.job.posting_id, 1)]), [])
        self.assertEqual(self.run_for(catalog=[]), [])
        self.model.with_structured_output.assert_not_called()

    def test_current_verified_source_only(self):
        for change in [dict(raw_text=""), dict(raw_text="수정된 본문"), dict(url="")]:
            self.assertEqual(self.run_for(catalog=[(replace(self.source, **change), self.job)]), [])
        expired = self.job.model_copy(update={"deadline": NOW, "version": 2})
        self.assertEqual(self.run_for(catalog=[(self.source, self.job),
                                               (replace(self.source, deadline=NOW), expired)]), [])
        self.model.with_structured_output.assert_not_called()

    def test_invented_quotes_or_unknown_ids_are_excluded(self):
        self.invoke.return_value = _Picks(items=[self.pick.model_copy(update={key: "없음"})
                                               for key in ("posting_id", "requirement_id", "portfolio_line")])
        self.assertEqual(self.run_for(), [])

    def test_verified_work_and_same_role_across_users(self):
        work = evidence("work", "설문 분석 결과를 집계했습니다.")
        self.profiles.add_evidence("s", "a", [work])
        self.profiles.put("s", "b", Profile(evidence=[DOC, work]))
        model = FakeModel(responses=[answer(item("survey", ("work", work.excerpt))), review(0)])
        a, = self.run_for(fit_llm=model)
        b, = self.run_for(user="b")
        self.assertEqual(a.fit["decision"], Decision.ACTION)
        self.assertEqual({c.quote for c in a.fit["citations"]}, {"설문 분석", work.excerpt})
        self.assertEqual(b.fit["decision"], Decision.HOLD)

    def test_design_role_and_updated_version(self):
        source = replace(self.source, title="UX Designer")
        job = self.job.model_copy(update={"position": source.title, "version": 2})
        line = "UX 디자인에서 사용자 설문 분석을 계속하고 싶어요."
        self.profiles.put("s", "d", Profile(evidence=[evidence("design", line, "portfolio")]))
        self.invoke.return_value = _Picks(items=[self.pick.model_copy(update={"portfolio_line": line})])
        result, = self.run_for(user="d", catalog=[(source, job)], seen=[(job.posting_id, 1)])
        self.assertEqual(result.portfolio_line, line)
        self.assertEqual(result.posting.position, source.title)


@unittest.skipUnless(test_db.URL and test_db.LOCAL, "로컬 PostgreSQL 필요")
class BatchTest(unittest.TestCase):
    def setUp(self):
        test_db.setUpModule()
        self.addCleanup(test_db.tearDownModule)
        self.pool = test_db.POOL
        with self.pool.connection() as conn:
            conn.execute("""insert into sessions (session_id,expires_at)
                            values ('s',now()+interval '1 hour'), ('other',now()+interval '1 hour'),
                                   ('expired',now()-interval '1 hour')""")
        profiles = PostgresProfiles(self.pool)
        for sid in ("s", "other", "expired"):
            profiles.put(sid, "guest", Profile(evidence=[DOC]))
        with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=ROW))) as client:
            self.source = list_postings(client, "example", 42)[0]
        with test_db.psycopg.connect(test_db.URL) as conn:
            sync_posting(conn, self.source, lambda *_: [
                Requirement(requirement_id="survey", text="설문 분석", level="required")])
        self.model = Mock()
        self.invoke = self.model.with_structured_output.return_value.invoke
        self.picks = _Picks(items=[_Pick(posting_id=self.source.posting_id,
                                         portfolio_line=LINE, requirement_id="survey")])
        self.invoke.return_value = self.picks

    def test_only_active_sessions_and_unseen_versions(self):
        seen = {("other", "guest"): {(self.source.posting_id, 1)}}
        result, = recommend_all(self.pool, [self.source], checked_at=NOW, llm=self.model, seen_by_user=seen)
        self.assertEqual(result[:2], ("s", "guest"))
        self.assertEqual(result[2].fit["decision"], Decision.HOLD)
        self.invoke.assert_called_once()
        self.assertEqual(test_db.count("checkpoints"), 0)
        self.assertEqual(test_db.count("submissions"), 0)

    def test_session_expiry_during_model_call_discards_results(self):
        def expire(*args):
            with self.pool.connection() as conn:
                conn.execute("update sessions set expires_at=now()")
            return self.picks

        self.invoke.side_effect = expire
        self.assertEqual(list(recommend_all(self.pool, [self.source], checked_at=NOW, llm=self.model)), [])
        self.invoke.assert_called()
