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

    def test_unreliable_claim_cannot_satisfy_a_requirement(self):
        for line in ("팀원이 Python 서버 구현, 저는 문서 작성", "Python API는 동료가 구현",
                     "Python 개발 경험이 없습니다", "Python을 사용해 본 적이 없어요",
                     "Python 개발을 하지 못했습니다", "Python 개발 경험: 없음"):
            for extent in ("full", "partial"):
                with self.subTest(line=line, extent=extent):
                    claim = Claim(requirement_id="0", kind="skill", source="resume", quote=line, extent=extent)
                    result = check(line, ["Python 개발"], claims=[claim])
                    self.assertEqual((result.gate, result.findings[0].status), ("check", "unknown"))

    def test_non_technical_experience_counts(self):
        """#162: 모델이 경험·기타로 분류한 줄도, 조사와 어미만 다르면 같은 경험으로 본다."""
        for asked, line in (("학습자를 가르친 경험", "학원에서 중학생에게 수학을 1년간 가르침"),
                            ("학습자를 가르친 경험", "학원에서 중학생에게 수학을 가르쳤습니다."),
                            ("교육 콘텐츠나 커리큘럼을 만든 경험", "중학생용 수학 문제집과 8주 커리큘럼을 직접 제작함"),
                            ("커리큘럼이나 교재 제작", "수학 커리큘럼을 만들었습니다")):
            for kind in ("experience", "other"):
                with self.subTest(asked=asked, line=line, kind=kind):
                    claim = Claim(requirement_id="0", kind=kind, source="resume", quote=line, extent="full")
                    result = check(line, [], [asked], [claim])
                    self.assertEqual((result.preferred_percent, result.findings[0].quote), (100, line))
                    half = check(line, [], [asked], [claim.model_copy(update={"extent": "partial"})])
                    self.assertEqual(half.preferred_percent, 50)

    def test_non_technical_experience_still_needs_own_matching_work(self):
        """#162·S09: 겹치는 말이 없거나, 남의 일·부정·희망이면 모델이 충족이라고 해도 인정하지 않는다."""
        asked = "학습자를 가르친 경험"
        for text, line in ((asked, "카페에서 음료를 제조함"), (asked, "행사 운영 경험을 쌓음"),
                           (asked, "동료가 학생을 가르침"), (asked, "학생을 가르친 경험은 없음"),
                           (asked, "학생을 가르치고 싶습니다"), (asked, "학생을 가르치는 것이 목표"),
                           ("교육 프로젝트 경험", "사내 프로그램 참여"), ("교육 프로젝트 경험", "게임 프로젝트를 진행함"),
                           ("Java 서비스 운영", "JavaScript 화면을 제작함"),
                           ("교육 경력 3년 이상", "교육 회사에서 근무함")):
            for kind in ("experience", "other"):
                with self.subTest(text=text, line=line, kind=kind):
                    claim = Claim(requirement_id="0", kind=kind, source="resume", quote=line, extent="full")
                    self.assertEqual(check(line, [text], claims=[claim]).findings[0].status, "unknown")
        line = "학원에서 수학을 가르침"
        claim = Claim(requirement_id="0", kind="education", source="resume", quote=line, extent="full")
        self.assertEqual(check(line, [asked], claims=[claim]).findings[0].status, "unknown")

    def test_individual_work_in_team_project(self):
        line = "팀 프로젝트에서 제가 중단 없는 Python 서버 배포를 구현했습니다"
        claim = Claim(requirement_id="0", kind="skill", source="resume", quote=line, extent="full")
        self.assertEqual(check(line, ["Python 개발"], claims=[claim]).gate, "met")

    def test_other_authors_commit_is_not_mine(self):
        item = Evidence(evidence_id="commit", kind="commit", author_id="x", title="Python 작업",
                        excerpt="Python API", location="a.py", version="v")
        match = RequirementMatch(requirement_id="0", status="confirmed", evidence_ids=["commit"])
        for author, gate in [("x", "met"), ("y", "check")]:
            result = check("", ["Python 개발"], profile=Profile(evidence=[item], confirmed_author_ids=[author]),
                           matches=[match])
            self.assertEqual(result.gate, gate)
