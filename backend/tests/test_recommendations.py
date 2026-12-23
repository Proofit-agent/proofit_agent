import os
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api import COOKIE, greenhouse
from backend.app.api.discovery import install
from backend.app.agents.base import AgentFailure
from backend.app.agents.experience import experience_agent
from backend.app.agents.fake import FAKE_AGENTS
from backend.app.agents.fit_search import FitSearchError
from backend.app.graph.reassessment import fit_agent, reassessment_agent
from backend.app.services.greenhouse_watch import collect, recommend_fresh
from backend.app.services.preferences import Preferences

from backend.app.services.greenhouse_sync import sync_posting
from backend.app.services.profiles import MemoryProfiles, PostgresProfiles, Profile
from backend.app.services.recommendations import (BatchStats, Filters, _matches, _Pick, _Picks, recommend,
                                                       recommend_all)
from backend.app.tools.greenhouse import list_postings
from backend.tests import test_db
from backend.tests.test_fit_search import FakeModel, answer, evidence, full_answer, item, review
from backend.tests.test_github import commit
from backend.tests.test_works import ME, REPO, github
from contracts import Decision, MatchStatus, Posting, Requirement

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

    def test_dropdown_values_match_english_titles(self):
        # 화면 드롭박스는 한글 값을 보내고 공고 제목은 영문이 많다
        for value, title in [("백엔드", "Senior Back-end Engineer"), ("백엔드", "Software Engineer, Backend"),
                             ("프론트엔드", "Staff Front-end Engineer"), ("풀스택", "AI Native Full Stack Engineer"),
                             ("모바일", "Staff iOS Engineer"), ("데브옵스", "Sr. AI DevOps Engineer"),
                             ("보안", "Security Engineer"), ("머신러닝", "Software Engineer, Machine Learning"),
                             ("머신러닝", "AI Agent Engineer, Intern"), ("데브옵스", "DevSecOps/공급망 보안 엔지니어"),
                             ("데이터 엔지니어", "Senior Data Engineer"), ("데이터 엔지니어", "Software Engineer, Data - 데이터 가치화")]:
            filters = Filters.for_profile(Profile(preferences=Preferences(positions=[value])))
            self.assertTrue(_matches(title, filters.positions), (value, title))
            self.assertFalse(_matches("Brand Marketing", filters.positions), value)
        levels = Filters.for_profile(Profile(preferences=Preferences(positions=["백엔드"], seniority=["스태프", "리드"])))
        self.assertTrue(_matches("Staff", levels.seniority) and _matches("Lead", levels.seniority))
        for value, terms in {"정규직": ["정규직", "Regular", "Full-time"], "계약직": ["Professional Contractor"],
                             "시간제": ["파트타임"], "인턴": ["Internship"]}.items():
            kinds = Filters.for_profile(Profile(preferences=Preferences(positions=["백엔드"], employment=[value])))
            for term in terms:
                self.assertTrue(_matches(term, kinds.employment), (value, term))

    def test_narrow_saved_terms_stay_narrow(self):
        # 넓은 드롭박스 값의 동의어가 이미 저장한 좁은 조건까지 넓히면 안 된다
        for saved, title in [("ios", "Staff Android Engineer"), ("sre", "ML Infrastructure Engineer"),
                             ("devops", "AI Infra Engineer Lead"), ("machine learning", "AI Platform Engineer")]:
            filters = Filters.for_profile(Profile(preferences=Preferences(positions=[saved])))
            self.assertFalse(_matches(title, filters.positions), (saved, title))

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

    def test_line_without_list_marker_matches_and_keeps_document_line(self):
        """#128: 모델이 글머리표나 번호를 빼고 돌려줘도 같은 줄로 본다. 후보에는 문서의 원래 줄을 남긴다."""
        for marker in ("- ", "* ", "• ", "· ", "1. ", "2) ", "(3) ", "● ", "■ ", "▶ ", "※ ", "– ", "・ ", "1. - "):
            with self.subTest(marker=marker):
                original = f"{marker}{LINE}"
                self.profiles.put("s", "m", Profile(evidence=[evidence("doc", f"소개\n  {original}  ", "portfolio")]))
                self.invoke.return_value = _Picks(items=[self.pick.model_copy(
                    update={"portfolio_line": LINE.replace(" ", "  ")})])
                result, = self.run_for(user="m")
                self.assertEqual(result.portfolio_line, original)

    def test_marker_needs_space_so_signed_numbers_stay(self):
        from backend.app.services.recommendations import _line_key

        self.assertEqual(_line_key("-3% 개선"), "-3% 개선")
        self.assertEqual(_line_key("  - 3% 개선 "), "3% 개선")

    def test_bad_pick_is_dropped_without_losing_good_ones(self):
        """#128: 원문에 없는 답은 그 답만 버리고 어떤 공고였는지 남긴다."""
        bad = self.pick.model_copy(update={"portfolio_line": "지어낸 줄"})
        self.invoke.return_value = _Picks(items=[bad, self.pick])
        dropped = []
        result, = self.run_for(dropped=dropped)
        self.assertEqual((result.portfolio_line, dropped), (LINE, [self.job.posting_id]))

    def test_repeat_pick_of_judged_posting_is_not_dropped(self):
        """같은 공고를 두 번 고르고 첫 판단이 SILENT여도 두 번째 답을 버린 답으로 세지 않는다(그래야 SILENT가 기록된다)."""
        self.invoke.return_value = _Picks(items=[self.pick, self.pick.model_copy(update={"requirement_id": "survey"})])
        dropped = []
        silent = lambda profiles, llm=None: lambda state: {"decision": Decision.SILENT, "matches": [], "citations": []}
        with patch("backend.app.services.recommendations.fit_agent", silent):
            self.assertEqual(self.run_for(dropped=dropped), [])
        self.assertEqual(dropped, [])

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

    def test_interest_is_not_the_action_evidence(self):
        work = evidence("work", "Created SQL reports")
        self.profiles.add_evidence("s", "a", [work])
        sql = Requirement(requirement_id="sql", text="SQL", level="required")
        job = self.job.model_copy(update={"requirements": [*self.job.requirements, sql],
                                          "raw_text": self.job.raw_text + " SQL"})
        model = FakeModel(responses=[full_answer(job.requirements, item("sql", ("work", work.excerpt))), review(0)])
        result, = self.run_for(catalog=[(replace(self.source, raw_text=job.raw_text), job)], fit_llm=model)
        self.assertEqual(result.requirement_id, "survey")
        self.assertEqual(result.interest_status, MatchStatus.UNVERIFIED)
        self.assertEqual(result.fit["decision"], Decision.ACTION)
        self.assertEqual(result.action_requirement_ids, ("sql",))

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

    def client(self, session="s"):
        app = FastAPI()
        app.state.current_session = lambda: session
        app.state.session_guard = lambda *_: nullcontext()
        app.state.watch = SimpleNamespace(profiles=PostgresProfiles(self.pool), connections=self.pool)
        install(app)
        return TestClient(app, base_url="http://testserver/api/users/guest/")

    def test_preferences_are_scoped_and_do_not_overwrite_portfolio(self):
        with self.client() as client, self.client("other") as other:
            for bad in ([], [" "], ["a"] * 7, ["x" * 61], ["\x00"]):
                self.assertEqual(client.put("preferences", json={"positions": bad}).status_code, 422)
            response = client.put("preferences", json={"positions": ["  Ｓales ", "sales"]}).json()
            self.assertEqual(response["preferences"]["positions"], ["sales"])
            self.assertTrue(response["portfolio"])
            self.assertIsNone(other.get("preferences").json()["preferences"])
            PostgresProfiles(self.pool).add_evidence("s", "guest", [evidence("work", "설문 분석")])
            self.assertEqual(client.get("preferences").json(), response)
            self.assertIsNone(client.delete("preferences").json()["preferences"])
            with patch("backend.app.api.discovery.fresh_sources") as fetch:
                self.assertFalse(client.post("recommendations").json()["items"])
                fetch.assert_not_called()

    def test_scoped_discovery_rechecks_portfolio_and_current_source(self):
        prefs = dict(positions=["브랜드 마케팅", "영업"], locations=["부산", "서울"],
                     seniority=["주니어"], employment=["전일제"])
        with self.client() as client, self.client("other") as other, \
                patch("backend.app.api.discovery.fresh_sources") as fetch, \
                patch("backend.app.services.recommendations.default_llm", return_value=self.model):
            fetch.return_value = ([self.source], False)
            other.put("preferences", json=prefs)
            client.put("preferences", json={**prefs, "locations": ["부산"]})
            self.assertFalse(client.post("recommendations").json()["items"])
            self.invoke.assert_not_called()
            client.put("preferences", json=prefs)
            result, = client.post("recommendations").json()["items"]
            self.assertEqual((result["portfolio_line"], result["requirement"]), (LINE, "설문 분석"))
            self.assertEqual((result["decision"], result["interest_status"]), ("HOLD", "unverified"))
            client.put("preferences", json={**prefs, "locations": ["서울", "부산"]})
            self.assertEqual(client.post("recommendations").json()["items"], [result])
            for sources in ([], [replace(self.source, location="")], [replace(self.source, raw_text="변경")]):
                fetch.return_value = (sources, False)
                self.assertFalse(client.post("recommendations").json()["items"])
            self.invoke.assert_called_once()
            self.assertEqual(test_db.count("checkpoints"), 0)
            self.assertEqual(test_db.count("submissions"), 0)
            fetch.return_value = ([self.source], False)
            PostgresProfiles(self.pool).put("s", "guest", Profile(preferences=Preferences(**prefs)))
            self.assertFalse(client.post("recommendations").json()["items"])
            self.invoke.assert_called_once()

    def automatic_news(self, client):
        client.put("preferences", json={"positions": ["marketing"]})

        def cycle(model=None):
            return list(recommend_all(self.pool, [self.source], checked_at=NOW, onboarded=True,
                                      llm=self.model, fit_llm=model))

        cycle()
        self.assertEqual(client.get("recommendations/news").json(), [])  # HOLD
        work = evidence("설문 보고서", "설문 분석 결과를 집계했습니다.")
        PostgresProfiles(self.pool).add_evidence("s", "guest", [work], ["me"])
        cycle(FakeModel(responses=[answer(item("survey", (work.evidence_id, work.excerpt))), review(0)]))
        cycle()
        notice, = client.get("recommendations/news").json()
        self.assertEqual(notice["requirements"], ["설문 분석"])
        self.assertEqual(self.invoke.call_count, 2)
        return notice

    def test_manual_refresh_keeps_only_unread_automatic_action(self):
        path = "recommendations/news"
        with self.client() as client, patch("backend.app.api.discovery.fresh_sources",
                                           return_value=([self.source], False)), \
                patch("backend.app.services.recommendations.default_llm", return_value=self.model):
            first = self.automatic_news(client)

            def refresh(key):
                work = evidence(key, "설문 분석 결과를 집계했습니다.")
                PostgresProfiles(self.pool).add_evidence("s", "guest", [work], ["me"])
                with patch("backend.app.services.recommendations.fit_agent",
                           side_effect=lambda profiles, llm: reassessment_agent(profiles, {"survey": ["설문 분석"]})):
                    result, = client.post("recommendations").json()["items"]
                    self.assertEqual(result["decision"], "ACTION")
                calls = self.invoke.call_count
                list(recommend_all(self.pool, [self.source], checked_at=NOW, onboarded=True, llm=self.model))
                self.assertEqual(self.invoke.call_count, calls)
                return client.get(path).json()

            notices = refresh("new")
            self.assertEqual(len(notices), 1)
            self.assertNotEqual(notices[0]["fingerprint"], first["fingerprint"])
            url = path + "/" + first["posting_id"]
            for notice, expected in [(first, 409), (notices[0], 204)]:
                body = dict(action="read", fingerprint=notice["fingerprint"])
                self.assertEqual(client.put(url, json=body).status_code, expected)
            self.assertEqual(refresh("another"), [])

    def test_failed_first_analysis_remains_retryable(self):
        self.check_first_analysis_retry(automatic=False)

    def test_first_analysis_recovers_on_next_collection(self):
        self.check_first_analysis_retry(automatic=True)

    def check_first_analysis_retry(self, *, automatic):
        self.enterContext(patch.dict(os.environ, DATABASE_URL=test_db.URL, COOKIE_SECURE="0",
                                     LLM_PROVIDER="openai"))
        self.enterContext(patch("backend.app.api.live.live_agents", return_value=FAKE_AGENTS))
        self.enterContext(patch("backend.app.api.greenhouse.live_agents", return_value=FAKE_AGENTS))
        self.enterContext(patch("backend.app.agents.fake._user", return_value={"resume_sentence": LINE}))
        app = greenhouse.create_app(serverless=True)
        user = "/api/users/guest/"
        news = user + "recommendations/news"
        save = user + "greenhouse/" + self.source.posting_id
        with self.client() as client:
            self.automatic_news(client)
        with TestClient(app) as browser:
            browser.cookies.set(COOKIE, "s")
            self.assertEqual(len(browser.get(news).json()), 1)
            agents = replace(FAKE_AGENTS, experience=experience_agent(app.state.profiles),
                             fit=reassessment_agent(app.state.profiles, {"survey": ["설문 분석"]}))
            app.state.watch.agents = replace(agents, fit=Mock(side_effect=AgentFailure("일시적 실패")))
            self.assertEqual(browser.put(save).status_code, 503)
            self.assertEqual(browser.get(user + "postings").json(), [])
            self.assertEqual(test_db.count("greenhouse_watches", "evaluated_version=0"), 1)
            pending = browser.get(news).json()
            self.assertEqual(len(pending), 1)
            self.assertTrue(pending[0]["pending"])
            with self.client("other") as other:
                self.assertEqual(other.get("recommendations/news").json(), [])
            app.state.watch.agents = agents
            if automatic:
                self.assertEqual(app.state.watch.pending(), 0)
            else:
                self.assertEqual(browser.put(save).status_code, 200)
            self.assertEqual(browser.get(news).json(), [])
            self.assertEqual(len(browser.get(user + "postings").json()), 1)
            self.assertEqual(test_db.count("greenhouse_watches"), 1)

    def test_silent_does_not_notify(self):
        with self.client() as client, patch("backend.app.services.recommendations.fit_agent",
                                            return_value=lambda state: {"decision": Decision.SILENT}):
            client.put("preferences", json={"positions": ["marketing"]})
            list(recommend_all(self.pool, [self.source], checked_at=NOW, onboarded=True, llm=self.model))
            self.invoke.assert_called_once()
            self.assertEqual(client.get("recommendations/news").json(), [])

    def test_news_is_private_and_read_survives_reconnect(self):
        path = "recommendations/news"
        with self.client() as client, self.client("other") as other:
            notice = self.automatic_news(client)
            url = path + "/" + notice["posting_id"]
            data = dict(action="read", fingerprint=notice["fingerprint"])
            self.assertEqual(other.get(path).json(), [])
            self.assertEqual(other.put(url, json=data).status_code, 409)
            self.assertEqual(client.put(url, json=dict(data, fingerprint="old")).status_code, 409)
        with self.client() as again:
            self.assertEqual(again.get(path).json(), [notice])
            self.assertEqual(again.put(url, json=data).status_code, 204)
        with self.client() as again:
            self.assertEqual(again.get(path).json(), [])
            self.assertEqual(self.invoke.call_count, 2)
            self.assertEqual(test_db.count("checkpoints"), 0)

    def test_news_dismiss_survives_preferences_and_filters_manual_search(self):
        with self.client() as client, patch("backend.app.api.discovery.fresh_sources",
                                           return_value=([self.source], False)):
            notice = self.automatic_news(client)
            url = "recommendations/news/" + notice["posting_id"]
            data = dict(action="dismiss", fingerprint=notice["fingerprint"])
            self.assertEqual(client.put(url, json=data).status_code, 204)
            self.assertFalse(client.post("recommendations").json()["items"])
            client.put("preferences", json={"positions": ["marketing", "sales"]})
            list(recommend_all(self.pool, [self.source], checked_at=NOW, onboarded=True, llm=self.model))
            self.assertEqual(self.invoke.call_count, 2)

    def test_news_rechecks_deadline_saved_and_evidence(self):
        with self.client() as client:
            self.automatic_news(client)
            with self.pool.connection() as conn:
                conn.execute("insert into greenhouse_watches(session_id,user_id,posting_id,evaluated_version) "
                             "values ('s','guest',%s,1)", (self.source.posting_id,))
            self.assertEqual(client.get("recommendations/news").json(), [])
            with self.pool.connection() as conn:
                conn.execute("delete from greenhouse_watches")
                conn.execute("update greenhouse_postings set posting_json=jsonb_set(posting_json,"
                             "'{deadline}',to_jsonb(now()-interval '1 hour'))")
            self.assertEqual(client.get("recommendations/news").json(), [])
            with self.pool.connection() as conn:
                conn.execute("update greenhouse_postings set posting_json=posting_json-'deadline'")
            PostgresProfiles(self.pool).add_evidence("s", "guest", [evidence("work", "설문 분석")])
            self.assertEqual(client.get("recommendations/news").json(), [])

    def test_new_work_refreshes_proof_and_pending_save_removes_card(self):
        with self.client() as client, patch("backend.app.api.discovery.fresh_sources",
                                           return_value=([self.source], False)), \
                patch("backend.app.services.recommendations.default_llm", return_value=self.model):
            client.put("preferences", json={"positions": ["marketing"]})
            first, = client.post("recommendations").json()["items"]
            self.assertEqual(first["decision"], "HOLD")
            work = evidence("설문 보고서", "설문 분석 결과를 집계했습니다.")
            PostgresProfiles(self.pool).add_evidence("s", "guest", [work], ["me"])
            model = FakeModel(responses=[answer(item("survey", (work.evidence_id, work.excerpt))), review(0)])
            with patch("backend.app.services.recommendations.fit_agent",
                       side_effect=lambda profiles, llm: fit_agent(profiles, llm=model)):
                second, = client.post("recommendations").json()["items"]
            self.assertEqual(second["decision"], "ACTION")
            self.assertEqual(client.get("recommendations/news").json(), [])
            self.assertEqual(second["evidence_titles"], [work.title])
            with self.pool.connection() as conn:
                conn.execute("insert into greenhouse_watches(session_id,user_id,posting_id) "
                             "values ('s','guest',%s)", (self.source.posting_id,))
            self.assertFalse(client.post("recommendations").json()["items"])
            self.assertEqual(self.invoke.call_count, 2)

    def test_marketing_recommendation_save_work_reassessment_and_alert(self):
        def agents(profiles):
            return replace(FAKE_AGENTS, experience=experience_agent(profiles),
                           fit=reassessment_agent(profiles, {"survey": ["응답 집계"]}))

        self.enterContext(patch.dict(os.environ, DATABASE_URL=test_db.URL, COOKIE_SECURE="0",
                                     LLM_PROVIDER="openai"))
        self.enterContext(patch("backend.app.api.live.live_agents", agents))
        self.enterContext(patch("backend.app.api.greenhouse.live_agents", agents))
        self.enterContext(patch("backend.app.agents.fake._user", return_value={"resume_sentence": LINE}))
        self.enterContext(patch("backend.app.api.live.GitHub",
                                return_value=github([commit("b", "feat: 응답 집계", account=ME)], [])))
        self.enterContext(patch("backend.app.api.discovery.fresh_sources",
                                return_value=([self.source], False)))
        self.enterContext(patch("backend.app.services.recommendations.default_llm", return_value=self.model))
        app = greenhouse.create_app(serverless=True)
        user = "/api/users/guest/"
        alerts = user + "alerts"
        state = user + "works/reassess"
        with TestClient(app) as client:
            other = TestClient(app)
            self.addCleanup(other.close)
            for browser in (client, other):
                self.assertTrue(browser.post("/api/session").is_success)
            self.assertTrue(client.put(user + "preferences", json={"positions": ["마케팅"]}).is_success)
            profile = {"title": "브랜드 마케팅 포트폴리오", "text": LINE}
            self.assertTrue(client.post(user + "works/portfolio", json=profile).is_success)
            result, = client.post(user + "recommendations").json()["items"]
            posting_id = result["posting_id"]
            self.assertEqual((result["portfolio_line"], result["decision"]), (LINE, "HOLD"))
            self.assertEqual(client.put(user + "greenhouse/" + posting_id).json()["decision"], "HOLD")
            self.assertFalse(client.post(user + "recommendations").json()["items"])
            self.assertEqual(client.get(alerts).json(), [])
            authors = client.post(user + "works/github/preview", json={"url": REPO}).json()["authors"]
            work = {"url": REPO, "author_ids": [authors[0]["author_id"]]}
            # First lose the initial background task, then stop after the graph commits.
            jobs = app.state.work_jobs
            with patch.object(jobs, "run"):
                self.assertTrue(client.post(user + "works/github", json=work).json()["reassessing"])
            reassess = app.state.reassess

            def stop_after_checkpoint(*args):
                self.assertEqual(reassess(*args)[posting_id].decision, Decision.ACTION)
                raise SystemExit

            key = (client.cookies[COOKIE], "guest")
            with patch.object(app.state, "reassess", stop_after_checkpoint), self.assertRaises(SystemExit):
                app.state.run_work_job(key)
            # #111: 알림은 재평가한 대화 잠금 안에서 바로 남는다. 작업 결과 저장 전에 멈춰도 알림은 있다
            early, = client.get(alerts).json()
            self.assertEqual((early["cause"], early["decision"]), ("work", "ACTION"))
            completed = client.get(state).json()
            self.assertFalse(completed["running"])
            self.assertFalse(completed["failed"])
            self.assertEqual(completed["results"][posting_id]["decision"], "ACTION")
            alert, = client.get(alerts).json()
            self.assertEqual(alert["id"], early["id"])
            self.assertEqual((alert["posting_id"], alert["version"], alert["read_at"]), (posting_id, 1, None))
            self.assertEqual(other.get(alerts).json(), [])
            self.assertEqual(other.put(f"{alerts}/{alert['id']}/read").status_code, 404)
            self.assertEqual(client.put(f"{alerts}/{alert['id']}/read").status_code, 204)
            self.assertFalse(client.post(user + "works/github", json=work).json()["reassessing"])
            self.assertTrue(client.post(state).is_success)
            same_alert, = client.get(alerts).json()
            self.assertEqual(same_alert["id"], alert["id"])
            self.assertIsNotNone(same_alert["read_at"])
            self.assertEqual(client.get("/api/outbox").json(), [])

    def test_collection_only_runs_for_opted_in_users(self):
        # 예제 보드의 설문 분석 공고는 국내 개발자 필터 밖이다. 추천 후보(fresh)는 필터를 통과한 공고만 받으므로
        # 이 테스트에서는 필터를 통과한 것으로 보고 옵트인 사용자에게만 추천하는지를 본다
        with self.client() as client, patch("backend.app.services.greenhouse_watch.list_postings",
                                           return_value=[self.source]), \
                patch("backend.app.services.greenhouse_watch.eligible", return_value=True), \
                patch("backend.app.services.recommendations.default_llm", return_value=self.model):
            fresh = []
            self.assertEqual(collect(test_db.URL, None, [], fresh), 0)
            self.assertEqual(recommend_fresh(test_db.URL, fresh), 0)
            self.invoke.assert_not_called()
            client.put("preferences", json={"positions": ["마케팅"]})
            self.assertEqual(collect(test_db.URL, None, []), 0)
            self.invoke.assert_not_called()  # 수집은 추천을 하지 않는다(#86 리뷰). 추천은 승인 전 재평가 뒤에 따로 한다
            for _ in range(2):
                fresh = []
                self.assertEqual(collect(test_db.URL, None, [], fresh), 0)
                self.assertEqual(recommend_fresh(test_db.URL, fresh), 0)
            self.invoke.assert_called_once()
            with patch("backend.app.api.discovery.fresh_sources", return_value=([self.source], False)):
                self.assertEqual(len(client.post("recommendations").json()["items"]), 1)
            self.invoke.assert_called_once()

    def test_time_budget_defers_remaining_users_to_the_next_run(self):
        """시간 예산이 끝나면 새 사용자를 시작하지 않는다. 이력이 그대로라 다음 주기에 평가한다."""
        stats = BatchStats()
        self.assertEqual(list(recommend_all(self.pool, [self.source], checked_at=NOW, llm=self.model,
                                            stats=stats, deadline=0)), [])
        self.invoke.assert_not_called()
        self.assertEqual((stats.deferred_users, stats.evaluated_users), (2, 0))  # 만료된 세션은 대상이 아니다
        self.assertEqual(len(list(recommend_all(self.pool, [self.source], checked_at=NOW, llm=self.model))), 2)

    def test_discovery_is_503_without_watch(self):
        """서버리스에서 시작 단계가 돌지 않았으면 승인과 같은 503으로 답한다."""
        app = FastAPI()
        app.state.current_session = lambda: "s"
        app.state.session_guard = lambda *_: nullcontext()
        install(app)
        with TestClient(app, base_url="http://testserver/api/users/guest/") as client:
            for method, path in (("get", "preferences"), ("put", "preferences"), ("post", "recommendations")):
                body = {"json": {"positions": ["마케팅"]}} if method == "put" else {}
                self.assertEqual(getattr(client, method)(path, **body).status_code, 503, (method, path))

    def test_only_active_sessions_and_unseen_versions(self):
        seen = {("other", "guest"): {(self.source.posting_id, 1)}}
        result, = recommend_all(self.pool, [self.source], checked_at=NOW, llm=self.model, seen_by_user=seen)
        self.assertEqual(result[:2], ("s", "guest"))
        self.assertEqual(result[2].fit["decision"], Decision.HOLD)
        self.invoke.assert_called_once()
        self.assertEqual(test_db.count("checkpoints"), 0)
        self.assertEqual(test_db.count("submissions"), 0)

    def batch(self, stats=None):
        return list(recommend_all(self.pool, [self.source], checked_at=NOW, llm=self.model, stats=stats))

    def test_history_and_portfolio_change_are_session_scoped(self):
        self.assertEqual(len(self.batch()), 2)
        self.assertEqual(self.batch(), [])
        self.assertEqual(self.invoke.call_count, 2)
        profiles = PostgresProfiles(self.pool)
        profiles.put("s", "guest", Profile(evidence=[DOC]))
        self.assertEqual(self.batch(), [])
        changed = DOC.model_copy(update={"excerpt": LINE + "\nNew project"})
        profiles.put("s", "guest", Profile(evidence=[changed]))
        self.assertEqual([s for s, _, _ in self.batch()], ["s"])
        self.assertEqual(self.invoke.call_count, 3)
        profiles.add_evidence("s", "guest", [evidence("note", "work", "til")])
        self.assertEqual([s for s, _, _ in self.batch()], ["s"])
        self.assertEqual(self.invoke.call_count, 4)

    def test_negative_results_cached_until_new_version(self):
        self.invoke.return_value = _Picks(items=[])
        stats = BatchStats()
        self.assertEqual(self.batch(stats), [])
        self.assertEqual((stats.evaluated_users, stats.failed_users), (2, 0))
        self.assertEqual(self.batch(), [])
        self.assertEqual(self.invoke.call_count, 2)
        self.source = replace(self.source, raw_text=self.source.raw_text + " updated")
        with test_db.psycopg.connect(test_db.URL) as conn:
            sync_posting(conn, self.source, lambda _, reqs: reqs)
        self.invoke.return_value = self.picks
        self.assertEqual([c.posting.version for _, _, c in self.batch()], [2, 2])

    def test_unverifiable_selection_is_not_cached_as_empty(self):
        self.invoke.return_value = _Picks(items=[self.picks.items[0].model_copy(
            update={"portfolio_line": "invented"})])
        stats = BatchStats()
        # #128: 사용자 주기를 실패시키지 않고 그 답만 버린다. 그 공고는 다음 주기에 다시 고른다
        with self.assertLogs("backend.app.services.recommendations", level="WARNING"):
            self.assertEqual(self.batch(stats), [])
        self.assertEqual((stats.failed_users, stats.dropped_picks, stats.evaluated_users), (0, 2, 2))
        self.invoke.return_value = self.picks
        self.assertEqual(len(self.batch()), 2)

    def test_invalid_then_silent_is_finished(self):
        pick = self.picks.items[0]
        self.invoke.return_value = _Picks(items=[pick.model_copy(update={"portfolio_line": "invented"}), pick])
        with patch("backend.app.services.recommendations.fit_agent",
                   return_value=lambda state: {"decision": Decision.SILENT}):
            self.assertEqual(self.batch(), [])
            self.assertEqual(self.batch(), [])
        self.assertEqual(self.invoke.call_count, 2)

    def test_invalid_cycles_are_bounded_and_reset_on_change(self):
        bad = self.picks.items[0].model_copy(update={"portfolio_line": "invented"})
        self.invoke.return_value = _Picks(items=[bad, bad])
        for calls in (2, 4, 6, 6):
            self.assertEqual(self.batch(), [])
            self.assertEqual(self.invoke.call_count, calls)
        self.source = replace(self.source, raw_text=self.source.raw_text + " updated")
        with test_db.psycopg.connect(test_db.URL) as conn:
            sync_posting(conn, self.source, lambda _, reqs: reqs)
        self.assertEqual(self.batch(), [])
        self.invoke.return_value = self.picks
        self.assertEqual(len(self.batch()), 2)

    def test_missing_requirements_only_retry_the_incomplete_posting(self):
        work = evidence("work", "설문 분석 결과를 집계했습니다.")
        PostgresProfiles(self.pool).add_evidence("s", "guest", [work], ["me"])
        before, after = [replace(self.source, job_id=i) for i in (41, 43)]
        with test_db.psycopg.connect(test_db.URL) as conn:
            for source in (before, after):
                sync_posting(conn, source, lambda *_: [
                    Requirement(requirement_id="survey", text="설문 분석", level="required")])
        sources = [before, self.source, after]
        pick = self.picks.items[0]
        self.invoke.return_value = _Picks(items=[pick.model_copy(update={"posting_id": s.posting_id})
                                                 for s in sources])
        good = [answer(item("survey", ("work", work.excerpt))), review(0)]

        def run(responses):
            return [c.posting.posting_id for _, _, c in recommend_all(
                self.pool, sources, checked_at=NOW, target=("s", "guest"), llm=self.model,
                fit_llm=FakeModel(responses=responses))]

        self.assertEqual(run([*good, answer(), answer(), *good]), [before.posting_id, after.posting_id])
        self.invoke.return_value = self.picks
        for calls in (2, 3, 3):
            self.assertEqual(run([answer(), answer()]), [])
            self.assertEqual(self.invoke.call_count, calls)
        self.source = replace(self.source, raw_text=self.source.raw_text + " updated")
        sources[1] = self.source
        with test_db.psycopg.connect(test_db.URL) as conn:
            sync_posting(conn, self.source, lambda _, reqs: reqs)
        self.assertEqual(run(good), [self.source.posting_id])

    def test_model_outage_does_not_exhaust_posting_retries(self):
        with patch("backend.app.services.recommendations.fit_agent") as factory:
            factory.return_value.side_effect = FitSearchError("timeout")
            for _ in range(3):
                stats = BatchStats()
                self.assertEqual(self.batch(stats), [])
                self.assertEqual((stats.failed_users, stats.dropped_picks), (2, 0))
        self.assertEqual(len(self.batch()), 2)

    def test_scan_budget_resumes_unprocessed_jobs_next_cycle(self):
        sources = [replace(self.source, job_id=i) for i in range(100, 121)]
        with test_db.psycopg.connect(test_db.URL) as conn:
            for source in sources:
                sync_posting(conn, source, lambda *_: [
                    Requirement(requirement_id="survey", text="설문 분석", level="required")])
        self.invoke.return_value = _Picks(items=[])
        for calls in (2, 4, 4):
            self.assertEqual(list(recommend_all(self.pool, sources, checked_at=NOW, llm=self.model)), [])
            self.assertEqual(self.invoke.call_count, calls)

    def test_failure_is_reported_and_retried(self):
        stats = BatchStats()
        self.invoke.side_effect = RuntimeError("sensitive details")
        with self.assertLogs("backend.app.services.recommendations", level="ERROR") as logs:
            self.assertEqual(self.batch(stats), [])
        self.assertNotIn("sensitive details", str(logs.output))
        self.assertEqual((stats.failed_users, stats.evaluated_users), (2, 0))
        self.invoke.side_effect = [RuntimeError(), self.picks]
        partial = BatchStats()
        with self.assertLogs("backend.app.services.recommendations", level="WARNING"):
            self.assertEqual(len(self.batch(partial)), 1)
        self.assertEqual((partial.failed_users, partial.candidates), (1, 1))
        self.invoke.side_effect = None
        self.assertEqual(len(self.batch()), 1)

    def test_overlapping_collection_claims_each_user_once(self):
        results = []

        def second_collection(*args):
            self.invoke.side_effect = None
            results.extend(self.batch())
            return self.picks

        self.invoke.side_effect = second_collection
        results.extend(self.batch())
        self.assertEqual(sorted(s for s, _, _ in results), ["other", "s"])
        self.assertEqual(self.invoke.call_count, 2)

    def test_profile_change_while_model_runs_does_not_poison_cache(self):
        def update(*args):
            for sid in ("s", "other"):
                PostgresProfiles(self.pool).put(sid, "guest", Profile(evidence=[DOC]))
            return self.picks

        self.invoke.side_effect = update
        self.assertEqual(self.batch(), [])
        self.invoke.side_effect = None
        self.assertEqual(len(self.batch()), 2)

    def test_session_expiry_during_model_call_discards_results(self):
        def expire(*args):
            with self.pool.connection() as conn:
                conn.execute("update sessions set expires_at=now()")
            return self.picks

        self.invoke.side_effect = expire
        self.assertEqual(list(recommend_all(self.pool, [self.source], checked_at=NOW, llm=self.model)), [])
        self.invoke.assert_called()
