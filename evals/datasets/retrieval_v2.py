"""검색 평가 v2 데이터셋을 읽고 정답을 계산한다(#69).

- 공고 50개: postings/*.json. 요건마다 skill이 있다
- 사용자 10명: users/*.json. 근거마다 증명하는 skill이 있다. U01은 data/examples의 사용자 A 본인 근거를 그대로 쓴다
- 요건 정답: 그 사용자의 근거 중 요건의 skill을 증명하는 근거
- 공고 관련도: 공통 요건(gen.*)을 뺀 필수 요건 중 정답 근거가 있는 비율이 RELEVANT 이상이면 2, PARTIAL 이상이면 1, 아니면 0
"""
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from contracts import Evidence, EvidenceKind

ROOT = Path(__file__).resolve().parent / "retrieval-v2"
EXAMPLES = Path(__file__).resolve().parents[2] / "data" / "examples"
RELEVANT, PARTIAL = 0.6, 0.3  # 필수 요건 4개 중 하나만 맞으면 무관

GROUPS = {"ai": "IT", "da": "IT", "ux": "예체능", "vid": "예체능", "mus": "예체능", "spt": "예체능",
          "mkt": "문과·상경", "trn": "문과·상경", "acc": "문과·상경", "nur": "보건"}


@dataclass(frozen=True)
class Requirement:
    requirement_id: str
    level: str
    skill: str
    text: str
    paraphrase: str


@dataclass(frozen=True)
class Posting:
    posting_id: str
    company: str
    position: str
    family: str
    role: str  # core, adjacent, fusion, other
    requirements: tuple[Requirement, ...]
    fusion_with: str | None = None

    def as_evidence(self) -> Evidence:
        """공고 찾기 색인에 넣는 모양. 요건 원문 한 줄씩."""
        text = "\n".join(r.text for r in self.requirements)
        return Evidence(evidence_id=self.posting_id, version=_hash(text), kind=EvidenceKind.TIL, author_id=None,
                        title=f"{self.position}", excerpt=text, location="문단 1")


@dataclass
class User:
    user_id: str
    job: str
    family: str
    profile: str
    evidence: list[Evidence]
    skills: dict[str, list[str]]
    traps: dict[str, str] = field(default_factory=dict)

    @property
    def group(self) -> str:
        return GROUPS[self.family]

    def gold(self, requirement: Requirement) -> list[str]:
        return [e.evidence_id for e in self.evidence if requirement.skill in self.skills[e.evidence_id]]


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def postings() -> list[Posting]:
    found = []
    for path in sorted((ROOT / "postings").glob("*.json")):
        for p in json.loads(path.read_text(encoding="utf-8"))["postings"]:
            found.append(Posting(posting_id=p["posting_id"], company=p["company"], position=p["position"],
                                 family=p["family"], role=p["role"], fusion_with=p.get("fusion_with"),
                                 requirements=tuple(Requirement(*r) for r in p["requirements"])))
    return sorted(found, key=lambda p: p.posting_id)


def _example_evidence(ids: list[str]) -> list[Evidence]:
    items = json.loads((EXAMPLES / "portfolios" / "evidence.json").read_text(encoding="utf-8"))["items"]
    by_id = {e["evidence_id"]: Evidence(**e) for e in items}
    return [by_id[i] for i in ids]


def users() -> list[User]:
    found = []
    for path in sorted((ROOT / "users").glob("*.json")):
        for u in json.loads(path.read_text(encoding="utf-8"))["users"]:
            if u.get("source") == "data/examples":
                evidence, skills, traps = _example_evidence(list(u["skills"])), u["skills"], {}
            else:
                evidence, skills, traps = [], {}, {}
                for e in u["evidence"]:
                    kind = EvidenceKind(e["kind"])
                    text = "\n".join(e["lines"])
                    evidence.append(Evidence(evidence_id=e["id"], version=_hash(text), kind=kind, author_id=u["author_id"],
                                             title=e["title"], excerpt=text,
                                             location=e.get("location", "문단 1")))
                    skills[e["id"]] = e["skills"]
                    if e.get("trap"):
                        traps[e["id"]] = e["trap"]
            found.append(User(user_id=u["user_id"], job=u["job"], family=u["family"], profile=u["profile"],
                              evidence=evidence, skills=skills, traps=traps))
    return found


def relevance(user: User, posting: Posting) -> int:
    """엑셀·영어·소통 같은 공통 요건(gen.*)은 어느 직군에나 있어 관련도에 넣지 않는다. 검색 질문으로는 쓴다."""
    required = [r for r in posting.requirements if r.level == "required" and not r.skill.startswith("gen.")]
    covered = sum(bool(user.gold(r)) for r in required) / len(required)
    return 2 if covered >= RELEVANT else 1 if covered >= PARTIAL else 0
