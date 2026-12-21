"""인터넷 없이 DA 구조화 답과 인용별 검토 결과를 재생한다."""
import unittest

from backend.app.agents.fit_search import _Answer, checked, find_support
from backend.tests.test_fit_search import FakeModel, answer, evidence, item, review
from contracts import MatchStatus, Requirement

BUILD = "평가와 자동화 테스트를 구축한 경험"
DEPLOY = "Docker 또는 클라우드 배포 경험"
SCORE = evidence("score", "답변 채점기 구현\n정답형 질문을 채점용으로 추가")
TEST = evidence("tests", "회귀 테스트 작성")
NOTE = evidence("note", "평가기를 직접 만들었다", "til")


def check(text, sources, parts=None, approved=(0, 1), status="confirmed", quotes=None, agent=False):
    req = Requirement(requirement_id="req", text=text, level="required")
    if quotes is None:
        quotes = [(e.evidence_id, e.excerpt.splitlines()[0]) for e in sources]
    claim = item("req", *quotes, status=status)
    if parts is not None:
        claim["parts"] = [dict(task=task, direct_quotes=indices) for task, indices in parts]
    if agent:
        model = FakeModel(responses=[answer(claim), review(*approved)], seen=[])
        return find_support([req], sources, llm=model)[0].match
    return checked(_Answer(requirements=[claim]), [req], sources, review=lambda pairs: set(approved))[0].match


class ContributionTest(unittest.TestCase):
    def test_both_tasks_need_direct_evidence(self):
        parts = [("평가 구축", [0]), ("테스트 구축", [1])]
        full = check(BUILD, [SCORE, TEST], parts, agent=True)
        self.assertEqual(full.status, MatchStatus.CONFIRMED)
        self.assertEqual(check(BUILD, [TEST], []).status, MatchStatus.PARTIAL)
        for indices in ([], [-1], [2]):
            with self.subTest(indices=indices):
                result = check(BUILD, [TEST], [("평가 구축", indices), ("테스트 구축", [0])])
                self.assertEqual(result.status, MatchStatus.PARTIAL)
                self.assertNotEqual(result.note, "이유")

    def test_one_of_several_alternatives_is_enough_even_after_review(self):
        result = check("자동화 테스트 또는 채점기 구현", [SCORE, TEST],
                       [("테스트 또는 채점기", [0, 1])], approved=[1], agent=True)
        self.assertEqual(result.status, MatchStatus.CONFIRMED)
        self.assertEqual(result.evidence_ids, ["tests"])
        self.assertNotEqual(result.note, "이유")

    def test_missing_task_even_if_same_source_remains(self):
        result = check(BUILD, [SCORE], [("채점기", [0]), ("테스트", [1])],
                       quotes=[("score", "답변 채점기 구현"), ("score", "테스트 작성")])
        self.assertEqual(result.status, MatchStatus.PARTIAL)

    def test_replacement_cannot_inherit_direct_quote_number(self):
        result = check(BUILD, [SCORE, TEST], [("평가 구축", [0]), ("테스트", [1])],
                       quotes=[("score", SCORE.excerpt.splitlines()[1]), ("tests", TEST.excerpt)],
                       approved=[1, 2])
        self.assertEqual(result.status, MatchStatus.PARTIAL)

    def test_til_never_fills_direct_work(self):
        parts = [("평가 구축", [0]), ("테스트", [1])]
        self.assertEqual(check(BUILD, [NOTE, TEST], parts).status, MatchStatus.PARTIAL)
        self.assertEqual(check(BUILD, [NOTE], parts).status, MatchStatus.SELF_REPORTED)
        self.assertEqual(check(BUILD, [TEST], parts, approved=[]).status, MatchStatus.UNVERIFIED)

    def test_never_promotes_a_weaker_answer(self):
        for status in ("partial", "unverified"):
            self.assertEqual(check("채점기 구현", [SCORE], [("채점기", [0])], status=status).status, status)

    def test_preparation_and_execution(self):
        prep = evidence("prep", "배포 스크립트 작성")
        self.assertEqual(check(DEPLOY, [prep], [("배포", [0])]).status, MatchStatus.PARTIAL)
        self.assertEqual(check("배포 스크립트 작성 경험", [prep]).status, MatchStatus.CONFIRMED)
        done = evidence("release", "스크립트로 운영 배포 완료")
        self.assertEqual(check(DEPLOY, [prep, done]).status, MatchStatus.CONFIRMED)

    def test_test_results_do_not_prove_implementation(self):
        data = evidence("data", "자동 채점용 데이터 추가")
        report = evidence("report", "테스트 75개 passed")
        self.assertEqual(check(BUILD, [data, report]).status, MatchStatus.PARTIAL)
        self.assertEqual(check(BUILD, [data, TEST], [("평가 구축", [0]), ("테스트", [1])]).status,
                         MatchStatus.PARTIAL)
        self.assertEqual(check("평가 데이터 작성 경험", [data]).status, MatchStatus.CONFIRMED)
