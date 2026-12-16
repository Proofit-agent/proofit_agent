"""개인 경험 분석. 등록한 근거 중 본인이 작성한 것만 다음 단계로 넘긴다.

팀 자료(team_doc)와 제출용 포트폴리오 문서(portfolio)는 근거가 아니라서 넘기지 않는다.
포트폴리오 문서는 적합도 검증이 프로필에서 따로 읽어 경험이 어디에 적혀 있는지 찾는 데만 쓴다.
TIL, 블로그 글, 노션 기록 같은 본인 기록(til)은 근거로 넘긴다.

지금은 작성자 확인까지만 한다. 모델로 경험 카드를 만드는 일은 다음 단계다.
"""
from backend.app.agents.base import Agent
from backend.app.services.profiles import Profiles
from contracts import AgentState, EvidenceKind, hash_evidence

NOT_EVIDENCE = (EvidenceKind.TEAM_DOC, EvidenceKind.PORTFOLIO)


class StaleEvidence(Exception):
    """사건을 만든 뒤 등록한 근거가 바뀌었다. 서버가 새 사건을 만들어야 한다."""


def experience_agent(profiles: Profiles) -> Agent:
    def run(state: AgentState) -> AgentState:
        event = state["event"]
        profile = profiles.get(event.session_id, event.user_id)
        # 팀 자료까지 전부 아는 곳은 여기뿐이라 해시를 여기서 확인한다
        if event.evidence_hash != hash_evidence(profile.evidence):
            raise StaleEvidence("사건의 근거 해시가 등록된 근거와 다릅니다.")
        if missing := set(event.evidence_ids) - {e.evidence_id for e in profile.evidence}:
            raise StaleEvidence(f"등록되지 않은 근거가 사건에 있습니다: {sorted(missing)}")
        mine = [e for e in profile.evidence
                if e.kind not in NOT_EVIDENCE and e.author_id in profile.confirmed_author_ids]
        return {"evidence": mine, "preparation": profile.preparation}

    return run
