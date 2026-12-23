"""직무는 자유 입력한다. 직종을 제한하지 않고 명시한 동의어만 확장한다."""
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    positions: list[str] = Field(min_length=1, max_length=6)
    locations: list[str] = Field(default_factory=list, max_length=6)
    seniority: list[str] = Field(default_factory=list, max_length=6)
    employment: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("*")
    @classmethod
    def terms(cls, values):
        result = []
        for value in values:
            term = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
            if not 1 <= len(term) <= 60 or any(unicodedata.category(c).startswith("C") for c in term):
                raise ValueError("각 조건은 1~60자의 표시 가능한 문자로 입력해 주세요.")
            if term not in result:
                result.append(term)
        return sorted(result)


def expand(terms, groups):
    result = set(terms).union(*(WIDER.get(term, ()) for term in terms))
    for group in groups:
        if result.intersection(group):
            result.update(group)
    return tuple(sorted(result))


ROLES = [
    ("마케팅", "marketing", "마케터", "marketer"), ("브랜드 마케팅", "brand marketing"),
    ("디자이너", "designer"), ("디자인", "design"), ("교육", "education"),
    ("영업", "sales"), ("채용", "recruiting", "recruiter"), ("회계", "accounting"),
    ("데이터 분석가", "data analyst"), ("프로덕트 매니저", "product manager"),
    ("소프트웨어 엔지니어", "software engineer"), ("머신러닝 엔지니어", "machine learning engineer"),
    # 화면의 희망 직무 드롭박스에 있는 값(frontend/src/lib/preferences.mjs). 영문 공고 제목도 찾는다
    ("백엔드", "backend", "back-end", "back end"), ("프론트엔드", "프런트엔드", "frontend", "front-end", "front end"),
    ("풀스택", "full stack", "full-stack", "fullstack"), ("모바일", "mobile"), ("안드로이드", "android"),
    ("데브옵스", "devops"), ("보안", "security"), ("머신러닝", "machine learning", "ml"),
    ("데이터 엔지니어", "data engineer", "engineer, data", "data analytics engineer"),
]
REGIONS = [("서울", "서울특별시", "seoul"), ("부산", "busan"), ("판교", "pangyo"),
           ("한국", "대한민국", "south korea", "republic of korea"), ("원격", "remote")]
LEVELS = [("신입", "entry level", "entry-level"), ("주니어", "junior"), ("시니어", "senior", "sr"),
          ("스태프", "staff"), ("리드", "lead")]
TYPES = [("인턴", "intern", "internship"), ("전일제", "full-time", "full time"), ("정규직", "regular"),
         ("시간제", "파트타임", "part-time", "part time"), ("계약직", "contract", "contractor")]
# 드롭박스에서 넓은 말을 고르면 좁은 말도 찾는다. 반대로는 넓히지 않는다(iOS만 적은 사람에게 Android를 보이지 않는다)
WIDER = {
    "모바일": ("ios", "android"),
    "데브옵스": ("sre", "devsecops", "infrastructure", "infra", "인프라"),
    "머신러닝": ("ai engineer", "ai agent", "ai infra", "ai platform", "foundation model", "foundation models"),
    "판교": ("성남", "분당", "seongnam", "bundang"),
    "정규직": ("전일제",),
}
