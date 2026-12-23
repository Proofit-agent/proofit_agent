"""등록한 GitHub·링크·파일을 공고에 맞춘 순서로 세우고, 링크와 파일을 포트폴리오 문서로 쓴다."""
import unittest

from backend.app.services.portfolio_order import work_order
from backend.app.services.profiles import MAX_DOCUMENT, MemoryProfiles, Profile, joined_materials, portfolio_document
from contracts import Evidence, Posting, RequirementMatch


def work(evidence_id, kind="commit", excerpt="본문", author_id="me"):
    return Evidence(evidence_id=evidence_id, version="v1", kind=kind, author_id=author_id, title=evidence_id + " 제목",
                    excerpt=excerpt, location="위치")


def match(requirement_id, status, *evidence_ids):
    return RequirementMatch(requirement_id=requirement_id, status=status, evidence_ids=list(evidence_ids))


POSTING = Posting.model_validate({
    "posting_id": "p1", "version": 1, "company": "회사", "position": "개발자", "raw_text": "원문",
    "requirements": [{"requirement_id": "must", "text": "필수", "level": "required"},
                     {"requirement_id": "must2", "text": "필수 2", "level": "required"},
                     {"requirement_id": "nice", "text": "우대", "level": "preferred"}]})


class WorkOrderTest(unittest.TestCase):
    def titles(self, matches, evidence, first=()):
        return [w.title for w in work_order(POSTING, matches, evidence, first)]

    def test_required_then_preferred_then_own_statement_then_unmatched(self):
        evidence = [work("me/none@1"), work("til", "til"), work("me/nice@1"), work("me/must@1"), work("me/must@2")]
        matches = [match("must", "partial", "me/must@1", "me/must@2"), match("nice", "confirmed", "me/nice@1"),
                   match("must2", "self_reported", "til")]
        self.assertEqual(self.titles(matches, evidence), ["me/must", "me/nice", "til 제목", "me/none"])

    def test_more_requirements_win_a_tie(self):
        matches = [match("must", "confirmed", "me/a@1", "me/b@1"), match("nice", "confirmed", "me/b@1")]
        self.assertEqual(self.titles(matches, [work("me/a@1"), work("me/b@1")]), ["me/b", "me/a"])

    def test_lead_suggestion_and_order_agree(self):
        matches = [match("must", "confirmed", "me/a@1"), match("must2", "confirmed", "me/b@1"),
                   match("nice", "confirmed", "me/b@1")]
        evidence = [work("me/a@1"), work("me/b@1")]
        self.assertEqual(self.titles(matches, evidence), ["me/b", "me/a"])
        self.assertEqual(self.titles(matches, evidence, ["me/a@1"]), ["me/a", "me/b"])

    def test_material_is_never_shown_as_confirmed(self):
        """커밋이 증명한 요건을 파일도 말하더라도 파일은 본인 진술이다."""
        order = work_order(POSTING, [match("must", "confirmed", "me/a@1", "til")], [work("til", "til"), work("me/a@1")])
        self.assertEqual([(w.kind, w.requirements[0][1].value) for w in order],
                         [("github", "confirmed"), ("material", "self_reported")])

    def test_unknown_evidence_is_ignored(self):
        self.assertEqual(self.titles([match("must", "confirmed", "mate/x@1", "me/a@1")], [work("me/a@1")]), ["me/a"])

    def test_work_added_after_the_judgment_is_not_called_unmatched(self):
        evidence = [work("me/a@1"), work("me/a@2"), work("me/none@1"), work("me/new@1"), work("til", "til")]
        order = work_order(POSTING, [match("must", "confirmed", "me/a@1"), match("must2", "self_reported", "til")],
                           evidence, new={"me/a@2", "me/new@1", "til"})
        self.assertEqual({w.title: (len(w.requirements), w.compared) for w in order},
                         {"me/a": (1, False), "me/none": (0, True), "me/new": (0, False), "til 제목": (0, False)})


class PortfolioDocumentTest(unittest.TestCase):
    def document(self, *evidence):
        return portfolio_document(Profile(evidence=list(evidence), confirmed_author_ids=["me"]))

    def test_links_and_files_become_the_document(self):
        found = self.document(work("me/a@1"), work("til-1", "til", "# 하나"), work("til-2", "til", "# 둘"),
                              work("til-3", "til", "남의 글", author_id="mate"))
        self.assertEqual((found.kind.value, found.excerpt), ("portfolio", "# 하나\n\n# 둘"))

    def test_github_only_has_no_document(self):
        self.assertIsNone(self.document(work("me/a@1")))

    def test_old_portfolio_still_works_and_can_be_deleted(self):
        old = work("portfolio", "portfolio", "예전 문서", author_id="self")
        self.assertEqual(self.document(old), old)
        self.assertEqual(self.document(old, work("til-1", "til", "새 파일")).excerpt, "예전 문서\n\n새 파일")
        profiles = MemoryProfiles()
        profiles.put("s", "u", Profile(evidence=[old]))
        self.assertTrue(profiles.remove_evidence("s", "u", "portfolio"))
        self.assertIsNone(portfolio_document(profiles.get("s", "u")))

    def test_newest_material_is_kept_whole_when_too_long(self):
        found = self.document(work("til-1", "til", "예전 줄\n" * 5000), work("til-2", "til", "새 줄\n" * 4000))
        self.assertLessEqual(len(found.excerpt), MAX_DOCUMENT)
        self.assertTrue(found.excerpt.endswith(("새 줄\n" * 4000).strip()))
        self.assertEqual(set(found.excerpt.splitlines()), {"예전 줄", "", "새 줄"})

    def test_only_materials_kept_whole_are_reported(self):
        def whole(*evidence):
            return joined_materials(Profile(evidence=list(evidence), confirmed_author_ids=["me"]))[1]
        old = work("til-1", "til", "첫 줄\n둘째 줄")
        self.assertEqual(whole(old, work("til-2", "til", "새 글")), {"til-1", "til-2"})
        self.assertEqual(whole(old, work("til-2", "til", "가" * MAX_DOCUMENT)), {"til-2"})
        self.assertEqual(whole(old, work("til-2", "til", "가" * (MAX_DOCUMENT - 7))), {"til-2"})  # 첫 줄만 담긴다
        self.assertEqual(whole(work("til-1", "til", "가" * (MAX_DOCUMENT + 1))), set())


if __name__ == "__main__":
    unittest.main()
