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
    result = set(terms)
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
]
REGIONS = [("서울", "서울특별시", "seoul"), ("부산", "busan"), ("판교", "pangyo"),
           ("한국", "대한민국", "south korea", "republic of korea"), ("원격", "remote")]
LEVELS = [("신입", "entry level", "entry-level"), ("주니어", "junior"), ("시니어", "senior")]
TYPES = [("인턴", "intern", "internship"), ("전일제", "full-time", "full time"),
         ("시간제", "part-time", "part time"), ("계약직", "contract")]
