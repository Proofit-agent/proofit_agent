"""요건을 필수 작업으로 나누고, 작업마다 지원자가 직접 한 근거가 남았는지 본다(#146)."""
from pydantic import BaseModel, Field, StrictInt


class Part(BaseModel):
    task: str = Field(description="함께 필요한 작업 하나. 선택 가능한 기술들은 한 작업으로 묶는다.")
    direct_quotes: list[StrictInt] = Field(description="각각 이 작업을 직접 보여 주는 quotes의 0부터 시작하는 번호. 없으면 []")


def covered(parts: list[Part], direct: set[int]) -> bool:
    """모든 필수 작업에 직접 근거(direct의 인용 번호)가 하나 이상 남았는가. 작업을 나누지 않은 답은 확인하지 못한 것으로 본다.

    줄이 그 작업을 직접 보여 주는지는 모델과 인용 검토가 정한다. 낱말로 다시 거르지 않는다. "볼륨", "정확도 82%" 같은
    낱말은 실제로 배포하거나 평가기를 만든 커밋에도 있어 맞는 근거를 깎는다(#147 리뷰).
    """
    return bool(parts) and all(part.task.strip() and direct & set(part.direct_quotes) for part in parts)
