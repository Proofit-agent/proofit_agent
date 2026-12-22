"""추천 이유 평가의 정답 맞추기와 집계. 모델을 부르지 않는다."""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from backend.app.services import recommendations
from backend.app.services.recommendations import _Pick, _Picks
from contracts import Citation, Decision, MatchStatus, RequirementMatch, SourceType
from evals.datasets import retrieval_v2 as data
from evals.experiments import recommendation_eval as ev


class Picker:
    """선별 모델 자리. 첫 호출에만 정해진 답을 준다."""

    def __init__(self, items, fail=False):
        self.items, self.calls, self.fail = items, 0, fail

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.fail:
            raise RuntimeError("모델 실패")
        return _Picks(items=self.items if self.calls == 1 else [])


def matches_for(posting, status=MatchStatus.UNVERIFIED):
    return [RequirementMatch(requirement_id=r.requirement_id, status=status, note="") for r in posting.requirements]


class RecommendationEvalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.users, cls.postings, cls.labels = data.users(), data.postings(), data.relabels()
        cls.user = next(u for u in cls.users if u.user_id == "U02")
        cls.offered = ev.choose(cls.user, cls.postings)
        cls.pairs, cls.by_id = ev.catalog(cls.offered)
        cls.ids = {p.posting_id: key for key, p in cls.by_id.items()}
        cls.document, cls.titles = ev.portfolio(cls.user)
        cls.lines = {line.strip() for line in cls.document.excerpt.splitlines() if line.strip()}

    def posting(self, relevance):
        return next(p for p in self.offered if data.relevance(self.user, p) == relevance)

    def proven(self, posting, proven=True):
        return next(r for r in posting.requirements
                    if bool(data.golds(self.user, posting, r, self.labels)["lenient"]) == proven)

    def pick(self, posting, line, requirement_id):
        return _Pick(posting_id=self.ids.get(posting.posting_id, "greenhouse-eval-99"), portfolio_line=line,
                     requirement_id=requirement_id)

    def test_offered_postings_match_one_production_cycle(self):
        """운영의 주기당 20개처럼 한 번에 준다. 관련 공고는 모두 들어가고 순서는 사용자마다 고정이다."""
        self.assertEqual(len(self.offered), ev.BATCH)
        related = {p.posting_id for p in self.postings if data.relevance(self.user, p) > 0}
        self.assertLessEqual(related, {p.posting_id for p in self.offered})
        self.assertEqual(self.offered, ev.choose(self.user, self.postings))
        now = datetime.now(timezone.utc)
        self.assertTrue(all(recommendations._eligible(s, j, recommendations.Filters(), now) for s, j in self.pairs))

    def test_portfolio_has_direction_and_one_line_per_evidence(self):
        self.assertIn(self.user.profile.strip(), self.lines)
        self.assertEqual(len(self.titles), len(self.user.evidence))

    def test_replay_follows_recommend_rules(self):
        good, other = self.posting(2), self.posting(0)
        requirement = good.requirements[0].requirement_id
        outside = next(p for p in self.postings if p not in self.offered)
        picks = [self.pick(good, self.user.profile, requirement),
                 self.pick(good, self.user.profile, requirement),  # 같은 공고
                 self.pick(other, "지어낸 줄", other.requirements[0].requirement_id),
                 self.pick(outside, self.user.profile, outside.requirements[0].requirement_id),  # 이번에 주지 않은 공고
                 self.pick(other, self.user.profile, "r99")]
        self.assertEqual(ev.replay(picks, self.by_id, self.lines),
                         ["used", "duplicate", "invalid", "invalid", "invalid"])
        third = [p for p in self.offered if p not in (good, other)][:3]
        picks = [self.pick(p, self.user.profile, p.requirements[0].requirement_id) for p in third]
        self.assertEqual(ev.replay(picks + picks[:1], self.by_id, self.lines)[-1], "stopped")

    def test_pick_reason_is_checked_against_gold(self):
        posting = self.posting(2)
        good = self.proven(posting)
        line = next(t for t, i in self.titles.items() if good.skill in self.user.skills[i])
        row = ev.pick_row(self.user, self.pick(posting, line, good.requirement_id), self.by_id, self.titles,
                          self.labels, "used")
        self.assertEqual((row["relevance"], row["line_kind"], row["requirement_proven"],
                          row["line_proves_requirement"]), (2, "experience", True, True))
        wrong = next(t for t, i in self.titles.items() if good.skill not in self.user.skills[i])
        row = ev.pick_row(self.user, self.pick(posting, wrong, good.requirement_id), self.by_id, self.titles,
                          self.labels, "used")
        self.assertIs(row["line_proves_requirement"], False)

    def test_candidate_counts_wrong_links_and_guards(self):
        def mixed(p):
            golds = [bool(data.golds(self.user, p, r, self.labels)["lenient"]) for r in p.requirements]
            return any(golds) and not all(golds)

        # 정답 근거가 있는 요건과 없는 요건이 함께 있는 공고. 무관(0) 공고가 있으면 그것을 쓴다
        posting = min((p for p in self.offered if mixed(p)), key=lambda p: data.relevance(self.user, p))
        irrelevant = int(data.relevance(self.user, posting) == 0)
        job = next(j for s, j in self.pairs if s.posting_id == self.ids[posting.posting_id])
        unproven = self.proven(posting, proven=False)
        proven = self.proven(posting)
        gold = set(data.golds(self.user, posting, proven, self.labels)["lenient"])
        stranger = next(e for e in self.user.evidence if e.evidence_id not in gold)
        some = self.user.evidence[0]
        changed = {
            unproven.requirement_id: RequirementMatch(requirement_id=unproven.requirement_id,
                                                      status=MatchStatus.CONFIRMED, evidence_ids=[some.evidence_id],
                                                      note="재방문율 987% 향상"),
            # 본인 진술도 정답이 아닌 근거를 이으면 잘못 연결로 센다
            proven.requirement_id: RequirementMatch(requirement_id=proven.requirement_id,
                                                    status=MatchStatus.SELF_REPORTED,
                                                    evidence_ids=[stranger.evidence_id], note=""),
        }
        matches = [changed.get(m.requirement_id, m) for m in matches_for(posting)]
        fit = {"decision": Decision.ACTION, "matches": matches,
               "citations": [Citation(source_type=SourceType.EVIDENCE, source_id=some.evidence_id,
                                      source_version=some.version, location=some.location,
                                      quote="원문에 없는 문장")]}
        candidate = SimpleNamespace(posting=job, fit=fit, requirement_id=unproven.requirement_id,
                                    interest_status=MatchStatus.CONFIRMED)
        row = ev.candidate_row(self.user, candidate, self.by_id, self.labels, self.document)
        run = {"picks": [], "candidates": [row], "relevant_offered": 0, "calls": 0, "input_tokens": 0,
               "output_tokens": 0, "cost": 0, "cost_complete": True}
        total = ev.tally([run])
        self.assertEqual((total["wrong_link"], total["linked_requirements"], total["unsupported_confirm"],
                          total["strong_requirements"], total["guard_unsupported_numbers"],
                          total["guard_quotes_not_in_source"], total["action_irrelevant"],
                          total["guard_confirm_without_citation"]), (2, 2, 1, 1, 1, 1, irrelevant, 0))

    def test_relevant_picks_count_each_run(self):
        """반복할 때 분모와 분자를 실행마다 같이 센다."""
        run = {"picks": [{"state": "used", "relevance": 2, "relevance_relabel": 2, "requirement_proven": True,
                          "line_kind": "direction", "line_proves_requirement": None}],
               "candidates": [], "relevant_offered": 4, "calls": 1, "input_tokens": 0, "output_tokens": 0,
               "cost": 0.5, "cost_complete": True}
        total = ev.tally([run, dict(run)])
        self.assertEqual((total["relevant_picks"], total["relevant_possible"]), (2, 6))

    def test_removed_bullet_uses_original_title(self):
        posting = self.posting(2)
        line = next(iter(self.titles))
        pick = self.pick(posting, line.removeprefix("- "), self.proven(posting).requirement_id)
        self.assertEqual(ev.replay([pick], self.by_id, self.lines), ["used"])
        row = ev.pick_row(self.user, pick, self.by_id, self.titles, self.labels, "used")
        self.assertEqual((row["source_line"], row["line_kind"]), (line, "experience"))
        self.assertNotEqual(row["line"], line)

    def test_invalid_pick_keeps_other_valid_picks(self):
        def pick(state):
            return {"state": state, "relevance": 2, "relevance_relabel": 2, "requirement_proven": True,
                    "line_kind": "direction", "line_proves_requirement": None}

        base = {"candidates": [], "relevant_offered": 3, "calls": 1, "input_tokens": 0, "output_tokens": 0,
                "cost": 0, "cost_complete": True}
        total = ev.tally([base | {"picks": [pick("used"), pick("invalid")]}, base | {"picks": [pick("used")]}])
        self.assertEqual((total["runs_with_invalid_picks"], total["relevant_picks"]), (1, 2))

    def test_evaluate_records_picks_candidates_and_failures(self):
        posting = self.posting(2)
        good = self.proven(posting)
        items = [self.pick(posting, self.user.profile, good.requirement_id),
                 self.pick(posting, "지어낸 줄", "r1")]

        def fit_agent(profiles, llm=None):
            return lambda state: {"decision": Decision.HOLD, "matches": matches_for(posting), "citations": []}

        with mock.patch.object(recommendations, "fit_agent", fit_agent):
            result = ev.evaluate(self.user, self.postings, self.labels, llm=Picker(items))
            failed = ev.evaluate(self.user, self.postings, self.labels, llm=Picker(items, fail=True))
        self.assertEqual([p["state"] for p in result["picks"]], ["used", "duplicate"])
        self.assertEqual([(c["posting"], c["decision"]) for c in result["candidates"]], [(posting.posting_id, "HOLD")])
        self.assertIn("모델 실패", failed["error"])
        summary = ev.score([result, failed | {"repeat": 0}])
        self.assertEqual((summary["total"]["runs"], summary["total"]["failed"], summary["total"]["used"]), (1, 1, 1))
        self.assertIn("| U02 |", ev.markdown({"created_at": "2026-12-18T00:00:00+00:00", "provider": "openai",
                                             "repeat": 1, "failed": [["U02", 0, "x"]], "summary": summary}))


if __name__ == "__main__":
    unittest.main()
