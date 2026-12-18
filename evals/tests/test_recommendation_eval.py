"""추천 이유 평가의 정답 맞추기와 집계. 모델을 부르지 않는다."""
import unittest
from types import SimpleNamespace
from unittest import mock

from backend.app.services import recommendations
from backend.app.services.recommendations import _Pick, _Picks
from contracts import Citation, Decision, MatchStatus, RequirementMatch, SourceType
from evals.datasets import retrieval_v2 as data
from evals.experiments import recommendation_eval as ev


class Picker:
    """선별 모델 자리. 첫 호출에만 정해진 답을 준다."""

    def __init__(self, items):
        self.items, self.calls = items, 0

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        return _Picks(items=self.items if self.calls == 1 else [])


class RecommendationEvalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.users, cls.postings, cls.labels = data.users(), data.postings(), data.relabels()
        cls.user = next(u for u in cls.users if u.user_id == "U02")
        cls.pairs, cls.by_id = ev.catalog(cls.postings)
        cls.ids = {p.posting_id: key for key, p in cls.by_id.items()}
        cls.document, cls.titles = ev.portfolio(cls.user)
        cls.lines = {line.strip() for line in cls.document.excerpt.splitlines() if line.strip()}

    def posting(self, relevance):
        return next(p for p in self.postings if data.relevance(self.user, p) == relevance)

    def proven(self, posting, proven=True):
        return next(r for r in posting.requirements
                    if bool(data.golds(self.user, posting, r, self.labels)["lenient"]) == proven)

    def test_catalog_passes_recommendation_filters(self):
        source, job = self.pairs[0]
        self.assertTrue(recommendations._eligible(source, job, recommendations.Filters(),
                                                  recommendations.datetime.now(recommendations.timezone.utc)))
        self.assertEqual(len(self.pairs), len(self.postings))

    def test_portfolio_has_direction_and_one_line_per_evidence(self):
        self.assertIn(self.user.profile.strip(), self.lines)
        self.assertEqual(len(self.titles), len(self.user.evidence))

    def test_pick_reason_is_checked_against_gold(self):
        posting = self.posting(2)
        good = self.proven(posting)
        line = next(t for t, i in self.titles.items() if good.skill in self.user.skills[i])
        row = ev.pick_row(self.user, _Pick(posting_id=self.ids[posting.posting_id], portfolio_line=line,
                                           requirement_id=good.requirement_id),
                          self.by_id, self.titles, self.labels, self.lines)
        self.assertEqual((row["valid"], row["relevance"], row["line_kind"], row["requirement_proven"],
                          row["line_proves_requirement"]), (True, 2, "experience", True, True))

        wrong = next(t for t, i in self.titles.items() if good.skill not in self.user.skills[i])
        row = ev.pick_row(self.user, _Pick(posting_id=self.ids[posting.posting_id], portfolio_line=wrong,
                                           requirement_id=good.requirement_id),
                          self.by_id, self.titles, self.labels, self.lines)
        self.assertIs(row["line_proves_requirement"], False)

    def test_made_up_line_or_requirement_is_dropped(self):
        posting = self.posting(2)
        for line, requirement in (("없는 줄", posting.requirements[0].requirement_id), (self.user.profile, "r99")):
            row = ev.pick_row(self.user, _Pick(posting_id=self.ids[posting.posting_id], portfolio_line=line,
                                               requirement_id=requirement),
                              self.by_id, self.titles, self.labels, self.lines)
            self.assertFalse(row["valid"])

    def test_candidate_flags_unsupported_judgments(self):
        posting = self.posting(0)
        key = self.ids[posting.posting_id]
        job = next(j for s, j in self.pairs if s.posting_id == key)
        unproven = self.proven(posting, proven=False)
        some = self.user.evidence[0]
        matches = [RequirementMatch(requirement_id=r.requirement_id, status=MatchStatus.UNVERIFIED, note="")
                   for r in posting.requirements if r is not unproven]
        matches.append(RequirementMatch(requirement_id=unproven.requirement_id, status=MatchStatus.CONFIRMED,
                                        evidence_ids=[some.evidence_id], note="재방문율 987% 향상"))
        fit = {"decision": Decision.ACTION, "matches": matches,
               "citations": [Citation(source_type=SourceType.EVIDENCE, source_id=some.evidence_id,
                                      source_version=some.version, location=some.location,
                                      quote="원문에 없는 문장")]}
        candidate = SimpleNamespace(posting=job, fit=fit, requirement_id=unproven.requirement_id,
                                    interest_status=MatchStatus.CONFIRMED)
        row = ev.candidate_row(self.user, candidate, self.by_id, self.labels, self.document)
        total = ev.tally([{"picks": [], "candidates": [row], "relevant_postings": 0, "calls": 0, "input_tokens": 0,
                           "output_tokens": 0, "cost": 0, "cost_complete": True}])
        self.assertEqual((total["unsupported_confirm"], total["unsupported_numbers"], total["quotes_not_in_source"],
                          total["action_irrelevant"], total["confirm_without_citation"]), (1, 1, 1, 1, 0))

    def test_evaluate_records_raw_picks_and_candidates(self):
        posting = self.posting(2)
        good = self.proven(posting)
        items = [_Pick(posting_id=self.ids[posting.posting_id], portfolio_line=self.user.profile,
                       requirement_id=good.requirement_id),
                 _Pick(posting_id=self.ids[posting.posting_id], portfolio_line="지어낸 줄", requirement_id="r1")]
        matches = [RequirementMatch(requirement_id=r.requirement_id, status=MatchStatus.UNVERIFIED, note="")
                   for r in posting.requirements]

        def fit_agent(profiles, llm=None):
            return lambda state: {"decision": Decision.HOLD, "matches": matches, "citations": []}

        with mock.patch.object(recommendations, "fit_agent", fit_agent):
            result = ev.evaluate(self.user, self.postings, self.labels, llm=Picker(items))
        self.assertEqual([p["valid"] for p in result["picks"]], [True, False])
        self.assertEqual([(c["posting"], c["decision"]) for c in result["candidates"]], [(posting.posting_id, "HOLD")])
        summary = ev.score([result])
        self.assertEqual((summary["total"]["picks"], summary["total"]["dropped_picks"],
                          summary["total"]["reason_line"]["direction"]), (2, 1, 1))
        self.assertIn("| U02 |", ev.markdown({"created_at": "2026-12-18T00:00:00+00:00", "provider": "openai",
                                             "repeat": 1, "failed": [], "summary": summary}))


if __name__ == "__main__":
    unittest.main()
