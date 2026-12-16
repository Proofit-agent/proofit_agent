"""검색 평가 v2 데이터셋의 짜임과 지표 계산을 확인한다. 임베딩 없이 돈다."""
import unittest
from collections import Counter

from backend.app.retrieval.chunks import split
from evals.datasets import retrieval_v2 as data
from evals.experiments import retrieval_v2 as experiment


class DatasetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.users, cls.postings = data.users(), data.postings()

    def test_size(self):
        self.assertEqual(len(self.users), 10)
        self.assertEqual(len({u.family for u in self.users}), 10)  # 직군이 모두 다르다
        self.assertEqual(len(self.postings), 50)
        self.assertGreaterEqual(len({p.family for p in self.postings}), 20)

    def test_ids_are_unique(self):
        self.assertEqual(len({p.posting_id for p in self.postings}), len(self.postings))
        ids = Counter(e.evidence_id for u in self.users for e in u.evidence)
        self.assertEqual([i for i, n in ids.items() if n > 1], [])
        for p in self.postings:
            self.assertEqual(len({r.requirement_id for r in p.requirements}), len(p.requirements), p.posting_id)

    def test_every_skill_is_asked_somewhere(self):
        asked = {r.skill for p in self.postings for r in p.requirements}
        for u in self.users:
            for evidence_id, skills in u.skills.items():
                self.assertLessEqual(set(skills), asked, evidence_id)

    def test_traps_prove_nothing(self):
        for u in self.users:
            for evidence_id in u.traps:
                self.assertEqual(u.skills[evidence_id], [], evidence_id)

    def test_names_are_fictional(self):
        for p in self.postings:
            self.assertTrue(p.company.startswith("가상기업 "), p.posting_id)

    def test_every_user_has_a_fitting_posting(self):
        for u in self.users:
            self.assertTrue(any(data.relevance(u, p) == 2 for p in self.postings), u.user_id)

    def test_fusion_postings_relate_to_both_families(self):
        by_family = {u.family: u for u in self.users}
        for p in (p for p in self.postings if p.role == "fusion"):
            for family in (p.family, p.fusion_with):
                self.assertGreaterEqual(data.relevance(by_family[family], p), 1, f"{p.posting_id} {family}")

    def test_other_families_are_not_relevant(self):
        for p in (p for p in self.postings if p.role == "other"):
            for u in self.users:
                self.assertEqual(data.relevance(u, p), 0, f"{u.user_id} {p.posting_id}")

    def test_relabel_covers_every_relevant_pair(self):
        labels = data.relabels()
        for u in self.users:
            for p in self.postings:
                if data.relevance(u, p):
                    for r in p.requirements:
                        self.assertIn((u.user_id, p.posting_id, r.requirement_id), labels)
        ids = {(u.user_id, e.evidence_id) for u in self.users for e in u.evidence}
        for (user_id, _, _), found in labels.items():
            self.assertLessEqual({(user_id, e) for e in found}, ids)

    def test_strict_gold_is_inside_lenient(self):
        labels = data.relabels()
        u, p = self.users[0], self.postings[0]
        for r in p.requirements:
            g = data.golds(u, p, r, labels)
            self.assertLessEqual(set(g["strict"]), set(g["skill"]))
            self.assertLessEqual(set(g["skill"]), set(g["lenient"]))

    def test_evidence_splits(self):
        for u in self.users:
            for e in u.evidence:
                self.assertTrue(split(e), e.evidence_id)


class MetricTest(unittest.TestCase):
    def test_ndcg(self):
        self.assertEqual(experiment.ndcg([2, 1, 0], [0, 1, 2]), 1.0)
        self.assertLess(experiment.ndcg([0, 1, 2], [0, 1, 2]), 1.0)
        self.assertEqual(experiment.ndcg([0, 0], [0, 0]), 0.0)

    def test_evidence_metrics(self):
        m = experiment.evidence_metrics(["x", "g1", "t", "g2"], ["g1", "g2"], {"t"})
        self.assertEqual(m, {"hit3": 1.0, "recall3": 0.5, "rr10": 0.5, "trap3": 1.0})
        # 정답 5개 중 3개를 찾으면 0.6이다(분모는 정답 수)
        self.assertEqual(experiment.evidence_metrics(["a", "b", "c"], list("abcde"), set())["recall3"], 0.6)

    def test_bootstrap_resamples_users(self):
        # 사용자 둘 중 하나만 차이가 있으면 구간이 0과 1을 모두 포함할 만큼 넓다
        low, high = experiment.bootstrap([0.0] * 50 + [1.0] * 50, ["a"] * 50 + ["b"] * 50)
        self.assertEqual((low, high), (0.0, 1.0))
        self.assertEqual(experiment.evidence_metrics(["x"], ["g"], set())["rr10"], 0.0)

    def test_bm25_run(self):
        result = experiment.run(None, runs=1)
        self.assertEqual(result["modes"], ["bm25"])
        self.assertEqual(result["dataset"]["posting_queries"], 30)
        for name in data.GOLDS:
            overall = result["summary"]["evidence"][name]["bm25"]["overall"]
            self.assertTrue(0 <= overall["hit3"] <= 1)


if __name__ == "__main__":
    unittest.main()
