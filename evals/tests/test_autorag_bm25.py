import unittest
from types import SimpleNamespace
from unittest.mock import patch

from evals.experiments.autorag_bm25 import USER_SPLITS, autorag_search


class AutoRAGComparisonTest(unittest.TestCase):
    def test_splits_exclude_real_example_user(self):
        dev, holdout = map(set, USER_SPLITS.values())
        self.assertFalse(dev & holdout)
        self.assertNotIn("U01", dev | holdout)

    def test_matching_chunks_are_deduplicated_after_ranking(self):
        chunks = [
            SimpleNamespace(text="검색 A", evidence_id="A"),
            SimpleNamespace(text="검색 B", evidence_id="B"),
            SimpleNamespace(text="검색 A2", evidence_id="A"),
            SimpleNamespace(text="무관한 근거", evidence_id="C"),
        ]

        def scores(_queries, ids, _tokenize, _model, _corpus):
            self.assertEqual(ids, ["0", "1", "2"])
            return [0.0, -0.1, 0.0]

        with patch("evals.experiments.autorag_bm25.split", return_value=chunks):
            search = autorag_search(
                SimpleNamespace(evidence=[object()]),
                lambda texts: [text.split() for text in texts],
                scores,
                lambda tokens: tokens,
            )
        self.assertEqual(search("검색"), ["A", "B"])
        self.assertEqual(search("없음"), [])
