import unittest

from evals.experiments.autorag_hybrid import CONFIGS, measure, select


class HybridComparisonTest(unittest.TestCase):
    def test_k_counts_chunks_and_counts_each_evidence_once(self):
        result = measure([
            (["first", "first", "wrong", "second"], {"first", "second"}, {"wrong"}),
            (["wrong"], set(), {"wrong"}),
        ])
        self.assertEqual(result["3"], {"recall": 0.5, "precision": 1 / 3, "trap_rate": 1.0})
        self.assertEqual(result["5"], {"recall": 1.0, "precision": 2 / 5, "trap_rate": 1.0})

    def test_dev_selection_filters_candidates_that_raise_trap_rate(self):
        dev = {"proofit": {"5": {"trap_rate": 0.2}}}
        for weight in CONFIGS["cc"]:
            dev[f"cc-{weight}"] = {"5": {"trap_rate": 0.3, "recall": 1.0}}
        dev["cc-0.5"]["5"] = {"trap_rate": 0.2, "recall": 0.8}
        self.assertEqual(select(dev, "cc"), 0.5)
