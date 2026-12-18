import unittest

from backend.app.agents.qualifications import Claim, assess
from backend.app.services.profiles import Profile
from contracts import Evidence, Posting, Requirement, RequirementMatch


def check(resume, required, preferred=(), claims=(), profile=None, matches=()):
    reqs = [Requirement(requirement_id=str(i), text=text,
                        level="required" if i < len(required) else "preferred")
            for i, text in enumerate([*required, *preferred])]
    post = Posting(posting_id="p", company="c", position="r", version=1,
                   raw_text=" ".join(required), requirements=reqs)
    return assess(post, profile or Profile(), matches, resume, claims)


class QualificationsTest(unittest.TestCase):
    def test_explicit_shortfall_precedes_unknown(self):
        result = check("최종 학력: 고졸", ["대졸 이상", "총 경력 3년 이상"])
        self.assertEqual(result.gate, "unmet")
        self.assertEqual([f.status for f in result.findings], ["unmet", "unknown"])
        self.assertIsNone(result.preferred_percent)
        self.assertEqual(check("학력: 학사", ["대졸 이상", "경력 3년 이상"]).gate, "check")

    def test_years_and_degree(self):
        req = ["3년 이상 경력", "학사 이상"]
        for text in ["총 경력 2년 11개월", "경력 3년", "총 경력 4년"]:
            result = check("학력: 석사\n" + text, req)
            self.assertEqual(result.gate, {"총 경력 2년 11개월": "unmet", "경력 3년": "check",
                                           "총 경력 4년": "met"}[text])
        self.assertEqual(check("총 경력 5년", ["마케팅 경력 3년 이상"]).gate, "check")
        self.assertEqual(check("최종학력: 학사 예정", ["학사 이상"]).gate, "check")
        self.assertEqual(check("학력: 고졸\n학력: 학사", ["대졸 이상"]).gate, "check")

    def test_quoted_document_and_weighting(self):
        line = "Python 서버 구현"
        claim = Claim(requirement_id="1", kind="skill", source="resume", quote=line, extent="full")
        partial = claim.model_copy(update={"requirement_id": "2", "extent": "partial"})
        result = check(line, ["대졸 이상"], ["Python", "Python 및 SQL"], [claim, partial])
        self.assertEqual((result.gate, result.preferred_percent), ("check", 75))
        self.assertEqual(result.findings[1].source, "resume")
        for bad in ["다른 문장", "Python 서버 구현 예정", "Python 서버 구현 안 함"]:
            result = check(bad, [], ["SQL", "Python"], [claim])
            self.assertEqual((result.gate, result.preferred_percent), ("none", 0))

    def test_other_authors_commit_is_not_mine(self):
        item = Evidence(evidence_id="commit", kind="commit", author_id="x", title="Python 작업",
                        excerpt="Python API", location="a.py", version="v")
        match = RequirementMatch(requirement_id="0", status="confirmed", evidence_ids=["commit"])
        for author, gate in [("x", "met"), ("y", "check")]:
            result = check("", ["Python 개발"], profile=Profile(evidence=[item], confirmed_author_ids=[author]),
                           matches=[match])
            self.assertEqual(result.gate, gate)
