"""정기 수집 대상. 근무지와 직무가 명시된 공고만 허용한다."""
import re
from unicodedata import normalize

from backend.app.tools.greenhouse import GreenhousePosting

BOARDS = ("coupang", "krafton", "daangn", "moloco", "sendbird")
KOREA = re.compile(
    r"\b(?:south korea|republic of korea|korea|seoul|seongnam|pangyo|bundang|busan|incheon|"
    r"daejeon|daegu|suwon|gyeonggi|jeju|ulsan|gwangju)\b|"
    r"대한민국|한국|서울|성남|판교|분당|부산|인천|대전|대구|수원|경기도|제주|울산|광주"
)
EXCLUDE = re.compile(
    r"관심\s*등록|인재\s*풀|expression of interest|talent pool|business development|"
    r"\b(?:director|manager|recruiter|sales|support engineer|head of|pd|pm)\b|사업\s*개발|채용\s*담당|"
    r"매니저|팀장|기획|"
    # 데이터센터·시설 운영처럼 개발 단어(data, security, infra)가 들어가도 설비 직무인 제목
    r"data\s*cent(?:er|re)|facilit(?:y|ies)|physical security|데이터\s*센터|시설|설비"
)
DEVELOPMENT = re.compile(
    r"\b(?:software|s/w|back[ -]?end|front[ -]?end|full[ -]?stack|ios|android|mobile|"
    r"machine learning|ml|ai|data|data analytics|devops|devsecops|site reliability|"
    r"platform|client|server|research|test automation|security automation|security|qa|infra(?:structure)?|product|"
    r"(?:ml|ai) (?:infra(?:structure)?|agent)|foundation model evaluation)"
    r"[ -]+(?:engineer|developer|programmer)\b|\b(?:sre|programmer|devsecops)\b|"
    # "Engineer, Backend"처럼 직군을 뒤에 쓰는 제목
    r"\b(?:engineer|developer),\s*(?:software|back[ -]?end|front[ -]?end|full[ -]?stack|ios|android|mobile|"
    r"machine learning|ml|ai|data|devops|platform|client|server|security|qa|infra(?:structure)?|product)\b|"
    r"(?:소프트웨어|백엔드|프론트엔드|서버|클라이언트|웹|앱|모바일|게임|플랫폼|머신러닝|데이터|인공지능|ai|보안|인프라|qa)"
    r"\s*(?:개발자?|엔지니어|프로그래머)"
)


def eligible(source: GreenhousePosting) -> bool:
    location = normalize("NFKC", source.location).casefold()
    title = normalize("NFKC", source.title).casefold()
    return bool(source.board in BOARDS and KOREA.search(location) and "north korea" not in location
                and not EXCLUDE.search(title) and DEVELOPMENT.search(title))
