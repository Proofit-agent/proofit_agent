import unittest
from collections import Counter
from unittest.mock import patch

from evals.experiments.da_v2 import SNAPSHOT, evaluate, load, report


class DAV2Test(unittest.TestCase):
    def setUp(self):
        self.data = load(SNAPSHOT)
        self.run = self.data["runs"][0]

    def test_snapshot_reproduces_both_stages_offline(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            rows = evaluate(self.data)
        self.assertEqual(len(rows), 88)
        self.assertEqual(sum(r["proposed"] == r["expected"] for r in rows), 60)
        self.assertEqual(sum(r["final"] == r["expected"] for r in rows), 55)
        self.assertEqual(Counter(r["requirement_id"] for r in rows if r["overclaim"]),
                         {"llm-eval": 7, "docker-deploy": 5})
        self.assertFalse(any(r["invalid_evidence"] or r["inconsistent"] for r in rows))
        self.assertIn("55/88", "\n".join(report(rows)))

    def test_document_ids_match_by_text_and_level(self):
        docs = [r for r in evaluate(self.data) if r["requirement_id"] == "project-docs"]
        self.assertEqual(len(docs), 8)
        self.assertTrue(all(r["final"] == "unverified" for r in docs))
        self.data["requirements"][0]["level"] = "preferred"
        with self.assertRaises(ValueError):
            evaluate(self.data)

    def test_missing_is_not_unverified(self):
        self.data["runs"] = [self.run]
        self.run["matches"] = []
        self.run["proposed"] = {}
        rows = evaluate(self.data)
        self.assertEqual(len(rows), 11)
        self.assertTrue(all(r["final"] is None and r["proposed"] is None for r in rows))
        self.assertIn("0/11", "\n".join(report(rows)))

    def test_duplicate_run_or_alias_fails(self):
        self.data["runs"].append(self.run)
        with self.assertRaises(ValueError):
            evaluate(self.data)
        self.data["runs"].pop()
        self.run["proposed"]["application-materials"] = "unverified"
        self.run["proposed"]["submission-materials"] = "unverified"
        with self.assertRaises(ValueError):
            evaluate(self.data)

    def test_unknown_requirement_fails(self):
        self.run["proposed"]["unknown"] = "confirmed"
        with self.assertRaises(ValueError):
            evaluate(self.data)

    def test_other_person_and_unlisted_ids_separate_from_alternate_evidence(self):
        self.data["runs"] = [self.run]
        self.run["matches"] = [dict(requirement_id="fastapi", status="confirmed",
                                    evidence_ids=["TEAM-RETRY", "UNKNOWN", "RAG-CALC", "RAG-CALC"])]
        row = next(r for r in evaluate(self.data) if r["requirement_id"] == "fastapi")
        self.assertEqual(row["missing_evidence"], ["MOA-AUTH"])
        self.assertEqual(row["invalid_evidence"], ["TEAM-RETRY", "UNKNOWN"])
        self.assertEqual(row["extra_evidence"], ["RAG-CALC", "TEAM-RETRY", "UNKNOWN"])

    def test_statement_alone_cannot_confirm_implementation(self):
        self.data["runs"] = [self.run]
        self.run["matches"] = [dict(requirement_id="llm-eval", status="confirmed", evidence_ids=["SELF-MAJOR"])]
        row = next(r for r in evaluate(self.data) if r["requirement_id"] == "llm-eval")
        self.assertTrue(row["inconsistent"])
        self.assertTrue(row["overclaim"])
