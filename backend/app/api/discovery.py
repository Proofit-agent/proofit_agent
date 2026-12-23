"""채팅 홈의 선호 조건과 맞춤 공고. 추천은 저장이나 지원을 실행하지 않는다."""
from datetime import datetime, timezone
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel
from psycopg.types.json import Jsonb

from backend.app.services.preferences import Preferences
from backend.app.services.profiles import Profile
from backend.app.services.recommendations import (BatchStats, acknowledge_news, current_results,
                                                  recommend_all, recommendation_news)
from backend.app.tools.greenhouse import list_postings
from contracts import EvidenceKind


class NewsFeedback(BaseModel):
    fingerprint: str
    action: Literal["read", "dismiss"]


def setup(profile):
    return {"preferences": profile.preferences,
            "portfolio": any(e.kind == EvidenceKind.PORTFOLIO and e.excerpt.strip() for e in profile.evidence)}


def fresh_sources(pool):
    # 목록에서 내려간 공고와 동기화 전인 버전을 과거 이력으로 다시 보여 주지 않는다.
    with pool.connection() as conn:
        boards = {r["posting_id"].removeprefix("greenhouse-").rsplit("-", 1)[0]
                  for r in conn.execute("select posting_id from greenhouse_postings")}
    sources = []
    incomplete = False
    with httpx.Client(timeout=10) as client:
        for board in sorted(boards):
            try:
                sources.extend(list_postings(client, board))
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                incomplete = True
    return sources, incomplete


def install(app: FastAPI):
    Session = Annotated[str, Depends(app.state.current_session)]
    path = "/api/users/guest/preferences"

    def watch():
        # 시작 단계(lifespan)가 돌지 않은 서버리스 인스턴스는 500 대신 승인과 같은 503으로 답한다
        found = getattr(app.state, "watch", None)
        if found is None:
            raise HTTPException(503, "서버가 아직 준비되지 않았어요. 잠시 후 다시 시도해 주세요.")
        return found

    @app.get(path)
    def read(session: Session):
        return setup(watch().profiles.get(session, "guest"))

    def change(session, preferences):
        with app.state.session_guard(session, "guest"):
            profile = Profile(preferences=preferences)
            with watch().connections.connection() as conn:
                conn.execute("""
                    insert into profiles(session_id,user_id,profile) values (%s,'guest',%s)
                    on conflict(session_id,user_id) do update
                    set profile=jsonb_set(profiles.profile,'{preferences}',excluded.profile->'preferences'),
                        updated_at=clock_timestamp(), recommendation_history=
                          jsonb_build_object('_feedback',coalesce(profiles.recommendation_history->'_feedback','{}'))
                    where profiles.profile->'preferences' is distinct from excluded.profile->'preferences'
                """, (session, Jsonb(profile.model_dump(mode="json"))))
            return read(session)

    @app.put(path)
    def save(session: Session, body: Preferences):
        return change(session, body)

    @app.delete(path)
    def stop(session: Session):
        return change(session, None)

    news = "/api/users/guest/recommendations/news"

    @app.get(news)
    def unread(session: Session, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return recommendation_news(watch().connections, session)

    @app.put(news + "/{posting_id}", status_code=204)
    def feedback(session: Session, posting_id: str, body: NewsFeedback):
        with app.state.session_guard(session, "guest"):
            if not acknowledge_news(watch().connections, session, posting_id, body.fingerprint, body.action):
                raise HTTPException(409, "추천이 변경됐어요. 최신 내용을 확인해 주세요.")

    @app.post("/api/users/guest/recommendations")
    def discover(session: Session):
        state = read(session)
        if not state["preferences"] or not state["portfolio"]:
            return dict(**state, items=[], busy=False, incomplete=False)
        pool = watch().connections
        sources, incomplete = fresh_sources(pool)
        stats = BatchStats()
        for _ in recommend_all(pool, sources, checked_at=datetime.now(timezone.utc),
                               target=(session, "guest"), onboarded=True, stats=stats):
            pass
        if stats.failed_users:
            raise HTTPException(503, "추천 분석을 완료하지 못했어요. 잠시 후 다시 시도해 주세요.")
        with app.state.session_guard(session, "guest"):
            items, busy = current_results(pool, session, "guest", sources)
            return dict(**read(session), items=items, busy=busy, incomplete=incomplete)
