"""적합도 검증 평가의 지표 계산과 쌍 고르기를 모델 없이 확인한다."""
import unittest
from types import SimpleNamespace

from evals.experiments import fit_eval


def row(kind, status, cited=(), lenient=(), traps=(), grade=2, group="IT", level="required"):
    return {"kind": kind, "status": status, "cited": list(cited), "lenient": list(lenient), "traps": list(traps),
            "grade": grade, "group": group, "level": level}


class ScoreTest(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(fit_eval.classify({"strict": ["a"], "lenient": ["a"]}), "should_find")
        self.assertEqual(fit_eval.classify({"strict": [], "lenient": []}), "should_not_find")
        self.assertEqual(fit_eval.classify({"strict": [], "lenient": ["a"]}), "ambiguous")

    def test_rates(self):
        rows = [row("should_not_find", "self_reported", cited=["trap"], traps=["trap"]),
                row("should_not_find", "unverified"),
                row("should_find", "confirmed", cited=["a", "x"], lenient=["a"]),
                row("should_find", "unverified", lenient=["b"]),
                row("ambiguous", "partial", cited=["c"], lenient=["c"])]
        s = fit_eval.score(rows)
        self.assertEqual(s["unsupported_confirm"], {"rate": 0.5, "n": 2})
        self.assertEqual(s["miss"], {"rate": 0.5, "n": 2})
        self.assertEqual(s["trap_cited_requirements"], 1)
        # 인용 4개(trap, a, x, c) 중 정답 밖은 trap, x
        self.assertEqual(s["citation_outside_gold"], {"rate": 0.5, "n": 4})
        self.assertEqual(s["kinds"], {"should_not_find": 2, "should_find": 2, "ambiguous": 1})

    def test_empty_groups_have_no_rate(self):
        s = fit_eval.score([row("ambiguous", "unverified")])
        self.assertEqual(s["miss"], {"rate": None, "n": 0})


class SelectTest(unittest.TestCase):
    def test_one_posting_per_grade(self):
        user = SimpleNamespace(user_id="U")
        postings = [SimpleNamespace(posting_id=i, role=r) for i, r in
                    (("P1", "core"), ("P2", "core"), ("P3", "adjacent"), ("P4", "fusion"), ("P5", "other"), ("P6", "fusion"))]
        grades = {"P1": 2, "P2": 2, "P3": 1, "P4": 1, "P5": 0, "P6": 0}
        labels = {("U", "P6", "r1"): set()}
        pairs = fit_eval.select_pairs([user], postings, labels, lambda u, p: grades[p.posting_id])
        # 관련도 2는 첫째, 관련도 1은 융합 공고 우선, 관련도 0은 재라벨이 있는 쌍
        self.assertEqual([p.posting_id for _, p in pairs], ["P1", "P4", "P6"])

    def test_two_strong_when_no_partial(self):
        user = SimpleNamespace(user_id="U")
        postings = [SimpleNamespace(posting_id=i, role="core") for i in ("P1", "P2", "P3")]
        grades = {"P1": 2, "P2": 2, "P3": 0}
        pairs = fit_eval.select_pairs([user], postings, {}, lambda u, p: grades[p.posting_id])
        self.assertEqual([p.posting_id for _, p in pairs], ["P1", "P2"])


if __name__ == "__main__":
    unittest.main()
