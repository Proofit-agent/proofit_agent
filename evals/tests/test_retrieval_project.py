"""공고 찾기 저장소 설명 비교 스크립트(#73). 실제 임베딩은 부르지 않는다. #72(검색 평가 v2)가 있어야 돈다."""
import unittest

from backend.tests.test_retrieval import FakeEmbeddings
from evals.experiments import retrieval_project as rp


class RetrievalProjectTest(unittest.TestCase):
    def test_only_u01_has_described_commits(self):
        users = {u.user_id: u for u in rp.data.users()}
        described = rp.projects()
        self.assertIn("hiju200208-png/rag_project", described)
        for user_id, user in users.items():
            pairs = rp.state_pairs(user, "full", described)
            changed = [b for a, b in pairs if a != b]
            if user_id == "U01":
                self.assertTrue(changed and all(b.startswith("[프로젝트: ") for b in changed))
            else:
                self.assertEqual(changed, [])
            self.assertEqual(rp.state_pairs(user, "profile", described), [(user.profile, user.profile)])

    def test_bm25_only_arms_are_identical(self):
        result = rp.run(None, 1)
        self.assertEqual(result["summary"]["base"], result["summary"]["project"])
        self.assertEqual(result["checks"]["others_max_abs_diff"], 0)
        self.assertEqual(result["described_users"], ["U01"])

    def test_description_reaches_posting_queries_only(self):
        """설명은 공고 찾기의 벡터 질문에만 간다. 근거 색인 임베딩과 다른 사용자는 그대로다."""
        made = []

        def factory():
            made.append(FakeEmbeddings())
            return made[-1]

        result = rp.run(factory, 1)
        self.assertEqual(result["checks"]["others_max_abs_diff"], 0)
        self.assertEqual(result["summary"]["base"]["evidence"], result["summary"]["project"]["evidence"])
        bm25 = {k: v for k, v in result["by_user"].items() if k.startswith("bm25|")}
        self.assertTrue(all(row["diff"] == 0 for rows in bm25.values() for row in rows.values()))
        # 설명이 붙은 임베딩 입력은 모두 공고 찾기 질문이다. 근거 색인의 청크 글에는 붙지 않는다
        queries = {b for u in rp.data.users() for a, b in rp.state_pairs(u, "full", rp.projects()) if a != b}
        described = {t for t in made[0].documents if t.startswith("[프로젝트: ")}
        self.assertTrue(described)
        self.assertLessEqual(described, queries)
        self.assertIn("U01", rp.report(result))


if __name__ == "__main__":
    unittest.main()
