"""PostgreSQL 마이그레이션 적용 후 DATABASE_URL, OPENAI_API_KEY를 환경에 설정한다.

uvicorn --factory backend.app.api.greenhouse:create_app
로컬 HTTP는 COOKIE_SECURE=0. /inbox?user=guest에서 저장하고 알림을 확인한다.
한 프로세스에서 시작할 때와 매 수집 완료 30분 뒤에 실행한다(GREENHOUSE_INTERVAL_SECONDS).
정기 수집은 developer_jobs의 다섯 보드(BOARDS)에서 마감 전인 국내 개발자 공고만 새로 가져온다.
이미 저장된 공고는 보드·직무 필터와 마감에 상관없이 계속 갱신하고, 맞춤 추천 후보에는 필터를 통과한 공고만 넣는다.
"""
import asyncio
import json
import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import httpx
import psycopg
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from openai import OpenAIError
from psycopg_pool import PoolTimeout

from backend.app import db
from backend.app.api.chat import model_error
from backend.app.services.developer_jobs import BOARDS
from backend.app.api.live import create_live_app, live_agents
from backend.app.api.work_jobs import hold
from backend.app.services.greenhouse_watch import EvaluationPending, GreenhouseWatch, collect, recommend_fresh
from backend.app.api.discovery import install as install_discovery
from contracts import AgentResponse

APPROVAL = re.compile(r"/api/conversations/(?P<user>[^/]+)/(?P<posting>greenhouse-[^/]+)/approval")
INBOX = Path(__file__).resolve().parents[3] / "frontend" / "src" / "app" / "inbox.html"
log = logging.getLogger(__name__)
CRON_JOBS = 3  # cron 한 번에 이어서 돌릴 남은 작업물 재평가 수. 함수 시간 한도 안에 수집까지 끝내기 위해서다


DOCUMENT_SESSIONS = 3
DOCUMENT_SECONDS = 45


def drain_documents(check):
    deadline = time.monotonic() + DOCUMENT_SECONDS
    for row in check.store.pending_checks(DOCUMENT_SESSIONS):
        if time.monotonic() >= deadline:
            break
        complete = check.refresh(row["session_id"], limit=3, deadline=deadline, automatic=True)
        check.store.finish_check(row, complete)


def refresh_documents(app, keys) -> None:
    """정기 수집이나 승인 전 재평가로 저장 공고의 판단이 바뀌면 저장한 이력서의 서류 비교도 다시 한다(#137 리뷰).

    명시적 저장 경로만 비교를 다시 하면, 새 버전에서는 이전 결과가 무효가 되어 "비교 대기 중"에 머문다.
    저장한 이력서가 없거나 입력이 같으면 refresh가 모델을 부르지 않는다. 실패는 refresh가 로그로 남긴다.
    """
    check = getattr(app.state, "document_check", None)
    if check is None:
        return
    for session_id in sorted({session for session, user in keys if user == "guest"}):
        check.refresh(session_id, automatic=True)


async def periodic(watch: GreenhouseWatch, url: str, boards: list[str], interval: int, stop: asyncio.Event,
                   app=None):
    with httpx.Client(timeout=15) as client:
        while not stop.is_set():
            fresh = []
            try:
                await asyncio.to_thread(collect, url, client, boards, fresh)
            except Exception as error:
                log.warning("Greenhouse 수집 실패 (%s)", type(error).__name__)
            done = set()
            try:
                await asyncio.to_thread(watch.pending, done)
            except Exception as error:
                log.warning("공고 재평가 실패 (%s)", type(error).__name__)
            if app is not None:
                try:
                    await asyncio.to_thread(refresh_documents, app, done)
                    check = getattr(app.state, "document_check", None)
                    if check and check.store.pool:
                        await asyncio.to_thread(drain_documents, check)
                except Exception as error:
                    log.warning("서류 비교 처리 실패 (%s)", type(error).__name__)
            # 맞춤 공고 추천은 승인 전 재평가 뒤에 한다
            await asyncio.to_thread(recommend_fresh, url, fresh)
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue


async def _approving(request: Request) -> bool:
    """승인(approve=true)만 최신 버전 확인을 거친다. 거절은 이전 버전 문장이라도 언제든 할 수 있어야 한다.

    본문을 읽을 수 없으면 확인을 거치게 한다. 형식 오류는 뒤의 경로가 422로 돌려준다.
    """
    try:
        body = json.loads(await request.body())
    except ValueError:
        return True
    return not (isinstance(body, dict) and body.get("approve") is False)


async def _evaluate(watch: GreenhouseWatch, session_id: str, user_id: str, posting_id: str, app=None) -> None:
    try:
        await asyncio.to_thread(watch.evaluate, session_id, user_id, posting_id)
    except Exception as error:
        # 다음 수집 주기의 pending()이 다시 시도한다.
        log.warning("공고 %s 승인 전 재평가 실패 (%s)", posting_id, type(error).__name__)
        return
    if app is not None:
        await asyncio.to_thread(refresh_documents, app, [(session_id, user_id)])


def _alert_reassessed(watch: GreenhouseWatch, *args) -> None:
    # 알림을 못 남겨도 재평가 결과는 이미 저장됐다. 작업물 재평가를 실패로 돌리지 않는다
    try:
        watch.reassessed(*args)
    except Exception as error:
        log.warning("작업물 재평가 알림 기록 실패 (%s)", type(error).__name__)


def create_app(*, serverless=False) -> FastAPI:
    url = os.environ["DATABASE_URL"]
    interval = int(os.getenv("GREENHOUSE_INTERVAL_SECONDS", "1800"))
    if interval < 60:
        raise ValueError("수집 주기는 최소 60초입니다.")
    boards = list(BOARDS)
    app = create_live_app(serverless=True) if serverless else create_live_app()
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(server: FastAPI):
        async with original(server):
            with db.pool(url, max_size=3) as connections, db.pool(url, max_size=2) as locks:
                watch = GreenhouseWatch(connections, locks, live_agents(server.state.profiles))
                server.state.watch = watch
                server.state.on_reassessed = lambda *args: _alert_reassessed(watch, *args)
                if serverless:
                    yield
                    return
                await asyncio.to_thread(watch.recover)
                stop = asyncio.Event()
                task = asyncio.create_task(periodic(watch, url, boards, interval, stop, app))
                try:
                    yield
                finally:
                    stop.set()
                    await task

    app.router.lifespan_context = lifespan
    if serverless:
        @app.get("/api/cron/greenhouse", include_in_schema=False)
        def cron(request: Request):
            token = os.getenv("CRON_SECRET", "")
            auth = request.headers.get("authorization", "")
            if not token or not secrets.compare_digest(auth.encode(), f"Bearer {token}".encode()):
                raise HTTPException(401)
            # 수집 중 다른 인스턴스가 시작돼도 모델 호출과 알림은 한 번만 실행한다.
            with psycopg.connect(url, connect_timeout=10) as lock:
                if not lock.execute("select pg_try_advisory_xact_lock(80, 1)").fetchone()[0]:
                    return {"skipped": True}
                hold(lock)
                # 공고 수집과 알림을 먼저 한다. 남은 작업물 재평가가 시간 한도를 다 써서 수집이 밀리지 않게 한다
                watch = app.state.watch
                fresh = []
                try:
                    with httpx.Client(timeout=15) as client:
                        failures = collect(url, client, boards, fresh)
                except Exception as error:
                    log.warning("Greenhouse 수집 실패 (%s)", type(error).__name__)
                    failures = 1
                done = set()
                failures += watch.pending(done)
                check = getattr(app.state, "document_check", None)
                if check and done:
                    try:
                        check.store.enqueue_checks([s for s, user in done if user == "guest"])
                    except Exception as error:
                        log.warning("서류 비교 등록 실패 (%s)", type(error).__name__)
                        failures += 1
                try:
                    # 알림 기능 전에 저장한 대화 이어받기. 쓰는 중인 대화는 건너뛰고 다음 cron이 한다
                    watch.recover()
                except Exception as error:
                    log.warning("이전 Greenhouse 대화 이어받기 실패 (%s)", type(error).__name__)
                    failures += 1
                # 화면을 닫아 남은 재평가. 열려 있으면 상태 조회가 먼저 끝낸다. 한 번에 몇 개만 하고 나머지는 다음 cron
                for key in app.state.work_jobs.pending()[:CRON_JOBS]:
                    try:
                        app.state.run_work_job(key)
                    except Exception as error:
                        log.warning("남은 작업물 재평가 실패 (%s)", type(error).__name__)
                        failures += 1
                # 맞춤 공고 추천은 승인 전 재평가와 남은 재평가 뒤에, 정해 둔 시간 안에서만 한다(#86 리뷰)
                failures += recommend_fresh(url, fresh)
                if check:
                    try:
                        drain_documents(check)
                    except Exception as error:
                        log.warning("서류 비교 대기열 처리 실패 (%s)", type(error).__name__)
                        failures += 1
                # Vercel cron은 실패를 다시 부르지 않는다. 503은 로그에 남기는 표시이고, 재시도는 다음 cron이다
                return JSONResponse({"failures": failures}, status_code=503 if failures else 200)

    Session = Annotated[str, Depends(app.state.current_session)]
    # 여러 번 눌러도 재평가는 대화마다 하나만 돌린다. task를 쥐고 있어야 도중에 사라지지 않는다
    evaluating: dict[tuple[str, str, str], asyncio.Task] = {}

    @app.middleware("http")
    async def reserve_source(request: Request, call_next):
        # 수집본과 같은 대화에 수동 정정본을 덮어쓰지 않는다.
        path = request.url.path.rstrip("/")
        if request.method == "PUT" and "/postings/greenhouse-" in path:
            return JSONResponse({"detail": "Greenhouse 공고는 원본에서 갱신합니다."}, status_code=409)
        approval = APPROVAL.fullmatch(path) if request.method == "POST" else None
        try:
            session_id = await asyncio.to_thread(app.state.resolve_session, request) if approval else None
        except HTTPException as error:
            return JSONResponse({"detail": error.detail}, status_code=error.status_code,
                                headers={"Cache-Control": "no-store"})
        except (PoolTimeout, psycopg.OperationalError):
            # 로그인 확인은 DB를 읽는다. 미들웨어 예외는 앱의 PoolTimeout 처리기를 거치지 않으니 같은 503을 직접 돌려준다
            return JSONResponse({"detail": "요청이 많아요. 잠시 후 다시 시도해 주세요."}, status_code=503,
                                headers={"Cache-Control": "no-store"})
        watch = getattr(app.state, "watch", None)
        if approval and session_id and serverless and watch is None:
            # 시작 단계(lifespan)가 돌지 않았다. 바뀐 공고 확인 없이 승인하면 이전 버전 문장이 제출될 수 있어 막는다
            return JSONResponse({"detail": "서버가 아직 준비되지 않았어요. 잠시 후 다시 시도해 주세요."}, status_code=503,
                                headers={"Cache-Control": "no-store"})
        if approval and session_id and watch and await _approving(request):
            return await approve(request, call_next, watch, session_id, approval["user"], approval["posting"])
        response = await call_next(request)
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    async def approve(request: Request, call_next, watch: GreenhouseWatch, session_id: str, user_id: str,
                      posting_id: str):
        # 수집과 같은 공고 잠금을 쥔 채 확인하고 승인까지 끝낸다. 확인 뒤 새 버전이 끼어들지 못한다.
        guard = watch.approving(session_id, user_id, posting_id)
        try:
            stale = await asyncio.to_thread(guard.__enter__)
        except db.ConversationBusy as error:
            return JSONResponse({"detail": str(error)}, status_code=409, headers={"Cache-Control": "no-store"})
        except PoolTimeout:
            # 미들웨어에서 난 예외는 앱의 PoolTimeout 처리기를 거치지 않아 500이 된다. 같은 503으로 돌려준다
            return JSONResponse({"detail": "요청이 많아요. 잠시 후 다시 시도해 주세요."}, status_code=503,
                                headers={"Cache-Control": "no-store"})
        waiting, task = False, None
        try:
            if stale:
                # 수집한 새 버전을 아직 평가하지 않았다. 이전 버전 문장은 승인하지 않고 바로 재평가를 시작한다.
                key = (session_id, user_id, posting_id)
                waiting = serverless and key not in evaluating  # 여러 번 눌러도 이 인스턴스에서는 한 요청만 기다린다
                if key not in evaluating:
                    evaluating[key] = asyncio.create_task(_evaluate(watch, *key, app))
                    evaluating[key].add_done_callback(lambda _: evaluating.pop(key, None))
                task = evaluating.get(key)
                response = JSONResponse({"detail": "공고가 바뀌어 다시 평가하고 있어요. 끝난 뒤 다시 확인해 주세요."},
                                        status_code=409)
            else:
                response = await call_next(request)
        except BaseException as error:
            await asyncio.to_thread(guard.__exit__, type(error), error, error.__traceback__)
            raise
        await asyncio.to_thread(guard.__exit__, None, None, None)
        if stale and waiting and task:
            # 응답 뒤 작업이 이어진다는 보장이 없어 응답 전에 끝낸다. 같은 공고를 이미 평가 중인 요청은 기다리지 않고
            # 바로 409를 돌려준다. 실패하면 다음 cron에서 재시도한다.
            await asyncio.shield(task)
        response.headers["Cache-Control"] = "no-store"
        return response

    install_discovery(app)

    @app.get("/inbox", include_in_schema=False)
    def inbox():
        return FileResponse(INBOX, media_type="text/html")

    @app.get("/api/users/{user_id}/greenhouse")
    def catalog(session_id: Session, user_id: str):
        return app.state.watch.catalog(session_id, user_id)

    @app.put("/api/users/{user_id}/greenhouse/{posting_id}")
    def save(session_id: Session, user_id: str, posting_id: str, tasks: BackgroundTasks) -> AgentResponse | None:
        try:
            response = app.state.watch.evaluate(session_id, user_id, posting_id, save=True)
            if user_id == "guest" and hasattr(app.state, "document_check"):
                app.state.document_check.schedule(tasks, session_id)
            return response
        except PermissionError:
            raise db.SessionGone() from None
        except EvaluationPending as error:
            raise HTTPException(503, str(error)) from None
        except OpenAIError as error:
            log.warning("공고 분석 실패 (%s)", type(error).__name__)
            raise HTTPException(503, "공고 분석을 마치지 못했어요. " + model_error(error)) from None
        except LookupError:
            raise HTTPException(404, "저장할 수 있는 공고를 찾지 못했어요.") from None

    @app.get("/api/users/{user_id}/alerts")
    def alerts(session_id: Session, user_id: str):
        return app.state.watch.alerts(session_id, user_id)

    @app.put("/api/users/{user_id}/alerts/{alert_id}/read", status_code=204)
    def read(session_id: Session, user_id: str, alert_id: int) -> None:
        if not app.state.watch.read(session_id, user_id, alert_id):
            raise HTTPException(404, "알림을 찾지 못했어요.")

    return app
