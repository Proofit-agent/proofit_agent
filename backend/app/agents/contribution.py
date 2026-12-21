"""원문 검토를 통과한 커밋으로 지원자가 직접 한 작업의 범위를 제한한다."""
import re

from pydantic import BaseModel, Field, StrictInt


class Part(BaseModel):
    task: str = Field(description="함께 필요한 작업 하나. 선택 가능한 기술들은 한 작업으로 묶는다.")
    direct_quotes: list[StrictInt] = Field(description="각각 이 작업을 직접 보여 주는 quotes의 0부터 시작하는 번호. 없으면 []")


# 평가용 입력·실행 결과만 있거나 배포 준비만 보이는 명확한 경우만 제한한다.
# 다른 형태의 줄은 단어가 없다는 이유만으로 기각하지 않는다.
_DEPLOY_PREP = re.compile(
    r"스크립트|템플릿|설정|준비|볼륨|dockerfile|compose\.ya?ml|manifest|systemd|^\s*run\s+mkdir\b", re.I)
_TEST_ARTIFACT = re.compile(
    r"채점용|정답형|평가\s*(?:자료|데이터|결과)|테스트\s*\d+\s*개|\b(?:passed|skipped)\b|"
    r"회귀\s*(?:결과|\()|토큰\s*/|(?:점수|재현성|정확도).{0,20}\d", re.I)


def scope_limit(requirement: str, lines: list[str]) -> str | None:
    """판단 근거가 준비·결과뿐일 때만 일부 확인으로 제한할 이유를 돌려준다."""
    if not lines:
        return None
    if (re.search(r"배포(?:를?\s*(?:해\s*본|한|수행한))?\s*경험", requirement)
            and not re.search(r"배포\s*(?:또는|혹은|이나|나)", requirement)
            and all(_DEPLOY_PREP.search(line) for line in lines)
            and not any(re.search(r"배포\s*(?:완료|성공|했|하였다|함|하고 운영)|\bdeployed\b", line, re.I)
                        for line in lines)):
        return "배포 준비는 확인했지만 실제 배포를 수행한 근거가 더 필요하다."
    if ("평가" in requirement and not re.search(r"평가\s*(?:자료|데이터|문항)", requirement)
            and re.search(r"구축|구현|개발", requirement)
            and not re.search(r"또는|혹은|중 하나", requirement)
            and all(_TEST_ARTIFACT.search(line) for line in lines)
            and not any(re.search(r"구축|구현|개발|def (?:evaluate|score)", line) for line in lines)):
        return "평가 자료나 테스트 결과는 확인했지만 평가를 직접 구축한 범위는 더 확인해야 한다."
    return None


def coverage_limit(requirement: str, parts: list[Part], direct: dict[int, str]) -> str | None:
    """각 필수 작업에 독립적으로 충분한 인용이 하나 이상 남아야 한다."""
    missing = "요건에 필요한 작업 중 직접 수행한 근거가 확인되지 않은 부분이 있다."
    if not parts:
        return missing
    lines = []
    for part in parts:
        proof = [direct[n] for n in part.direct_quotes if n in direct]
        if not part.task.strip() or not proof:
            return missing
        if reason := scope_limit(part.task, proof):
            return reason
        lines.extend(proof)
    return scope_limit(requirement, lines)
