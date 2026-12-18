"""총괄이 부르는 네 에이전트의 자리.

에이전트는 공통 상태를 받아 자기가 맡은 값만 돌려주는 함수다. 이 약속만 지키면
가짜를 실제 구현으로 바꿔도 총괄 코드는 그대로다.
"""
from collections.abc import Callable
from dataclasses import dataclass, fields

from contracts import AgentState

Agent = Callable[[AgentState], AgentState]


class AgentFailure(Exception):
    """에이전트가 예상한 이유로 일을 마치지 못했다. 예: 모델이 두 번 물어도 쓸 수 있는 답을 주지 않음.

    총괄은 이 실패를 HOLD 응답으로 알리고 사건을 처리 완료로 남기지 않는다. 같은 사건을 다시 보내면 이어서 처리한다.
    버그처럼 예상하지 못한 예외는 이 클래스를 쓰지 않고 그대로 올라가게 둔다.
    """

    agent: str = ""  # 실패한 에이전트 자리. call()이 채운다

# 에이전트가 돌려줘야 하는 값. 하나라도 빠지거나 남의 값을 돌려주면 오류가 난다.
OUTPUTS = {
    "posting": {"posting", "changed_requirement_ids"},
    "experience": {"evidence", "preparation"},
    "fit": {"matches", "decision", "reason", "citations", "ask_user"},
    "strategy": {"pack"},
}


@dataclass(frozen=True)
class Agents:
    posting: Agent  # 공고 분석
    experience: Agent  # 개인 경험 분석
    fit: Agent  # 적합도 검증
    strategy: Agent  # 지원 전략 작성


def call(agents: Agents, name: str, state: AgentState) -> AgentState:
    try:
        output = getattr(agents, name)(state)
    except AgentFailure as error:
        error.agent = name
        raise
    optional = {"fit_author_ids"} if name == "fit" else set()
    if set(output) - optional != OUTPUTS[name]:
        raise ValueError(f"{name} 에이전트는 {sorted(OUTPUTS[name])}만 모두 돌려줘야 한다: {sorted(output)}")
    return output


assert set(OUTPUTS) == {f.name for f in fields(Agents)}
