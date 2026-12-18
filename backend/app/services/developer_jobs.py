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
    r"\b(?:director|manager|recruiter|sales|support engineer|head of)\b|사업\s*개발|채용\s*담당"
)
DEVELOPMENT = re.compile(
    r"\b(?:software|s/w|back[ -]?end|front[ -]?end|full[ -]?stack|ios|android|mobile|"
    r"machine learning|ml|ai|data|data analytics|devops|devsecops|site reliability|"
    r"platform|client|server|research|test automation|security automation|"
    r"(?:ml|ai) (?:infra(?:structure)?|agent)|foundation model evaluation)"
    r"[ -]+(?:engineer|developer|programmer)\b|\b(?:sre|programmer|devsecops)\b|"
    r"(?:소프트웨어|백엔드|프론트엔드|서버|클라이언트|웹|앱|모바일|게임|플랫폼|머신러닝|데이터|인공지능|ai)"
    r"\s*(?:개발자?|엔지니어|프로그래머)"
)


def eligible(source: GreenhousePosting) -> bool:
    location = normalize("NFKC", source.location).casefold()
    title = normalize("NFKC", source.title).casefold()
    return bool(source.board in BOARDS and KOREA.search(location) and "north korea" not in location
                and not EXCLUDE.search(title) and DEVELOPMENT.search(title))
