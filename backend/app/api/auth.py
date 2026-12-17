"""Google → Supabase Auth(PKCE) → 기기별 Proofit HttpOnly 쿠키."""
import base64
import hashlib
import os
import re
import secrets
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import logging

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from backend.app.services.sessions import PostgresSessions, Sessions

log = logging.getLogger(__name__)
LOGIN = "proofit_login"
VERIFIER = "proofit_verifier"
CALLBACK = "/api/auth/callback"
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def _origin(value: str, secure: bool) -> bool:
    url = urlsplit(value)
    return bool(url.hostname and not (url.username or url.password or url.path or url.query or url.fragment)
                and (url.scheme == "https" or (not secure and url.scheme == "http"
                                              and url.hostname in ("localhost", "127.0.0.1"))))


def _exchange(base: str, key: str, code: str, verifier: str) -> tuple[UUID, str]:
    with httpx.Client(headers={"apikey": key}, timeout=12) as client:
        session = client.post(base + "/token?grant_type=pkce",
                              json={"auth_code": code, "code_verifier": verifier}).raise_for_status().json()
        user = client.get(base + "/user", headers={
            "Authorization": "Bearer " + session["access_token"]
        }).raise_for_status().json()
    # 이름·이메일은 계정 키로 쓰지 않는다. 화면에는 일부 가린 이메일만 표시한다.
    email = user.get("email") or ""
    if not user.get("email_confirmed_at") or "@" not in email or user.get("is_anonymous"):
        raise ValueError("unverified")
    return UUID(user["id"]), _masked(email)


def _masked(email: str) -> str:
    """화면과 DB에 남길 표시명. 짧은 주소도 전부 드러나지 않게 @ 앞은 최대 2글자이면서 적어도 1글자는 가린다."""
    local, domain = email.rsplit("@", 1)
    return f"{local[:max(0, min(2, len(local) - 1))]}***@{domain}"


def install(app: FastAPI, sessions: Sessions, secure: bool, guest_cookie: str):
    project = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    origin = os.getenv("PROOFIT_APP_ORIGIN", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
    postgres = isinstance(sessions, PostgresSessions)
    enabled = bool(postgres and key and re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co", project)
                   and _origin(origin, secure))
    base = project + "/auth/v1"

    def identity(request: Request):
        if not hasattr(request.state, "member"):
            token = request.cookies.get(LOGIN)
            request.state.member = sessions.login(token) if token and postgres else None
        return request.state.member

    def context(request: Request) -> str:
        if not identity(request):
            return "guest"
        return hashlib.sha256(("tab:" + request.cookies[LOGIN]).encode()).hexdigest()[:24]

    def resolve(request: Request) -> str | None:
        member = identity(request)
        # 다른 탭의 계정 변경이나 쿠키 만료 뒤 이전 화면이 새 계정에 쓰는 것을 막는다.
        expected = request.headers.get("x-proofit-context")
        if expected and expected != context(request):
            raise HTTPException(401, "로그인 상태가 바뀌었어요. 새로고침해 주세요.")
        if member:
            return member["session_id"]
        guest = request.cookies.get(guest_cookie)
        return None if guest and guest.startswith("member:") else guest

    @app.get("/api/auth/me")
    def me(request: Request, response: Response):
        response.headers.update(NO_STORE)
        member = identity(request)
        return {"enabled": enabled, "label": member["label"] if member else None, "context": context(request)}

    @app.post("/api/auth/google")
    def google(request: Request, response: Response):
        if not enabled:
            raise HTTPException(503, "Google 로그인 설정이 필요해요.")
        if request.headers.get("origin") != origin:
            raise HTTPException(403, "로그인 주소를 확인해 주세요.")
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        response.headers.update(NO_STORE)
        response.set_cookie(VERIFIER, verifier, httponly=True, secure=secure, samesite="lax",
                            max_age=600, path=CALLBACK)
        return {"url": base + "/authorize?" + urlencode({
            "provider": "google", "redirect_to": origin + CALLBACK, "code_challenge": challenge,
            "code_challenge_method": "s256", "prompt": "select_account",
        })}

    @app.get(CALLBACK, include_in_schema=False)
    def callback(request: Request, code: str = ""):
        verifier = request.cookies.get(VERIFIER)
        result = RedirectResponse("/?login=failed", 303, headers=NO_STORE)
        result.delete_cookie(VERIFIER, path=CALLBACK, secure=secure, httponly=True)
        if not enabled or not code or not verifier:
            return result
        try:
            account, label = _exchange(base, key, code, verifier)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return result
        try:
            token = sessions.sign_in(account, label, request.cookies.get(LOGIN))
        except psycopg.Error as error:  # PoolTimeout 포함. JSON 오류 대신 앱으로 돌아가 실패를 알린다
            log.warning("로그인 저장 실패 (%s)", type(error).__name__)
            return result
        result.set_cookie(LOGIN, token, httponly=True, secure=secure, samesite="lax",
                          max_age=int(sessions.ttl.total_seconds()))
        result.headers["location"] = "/?login=success"
        return result

    @app.post("/api/auth/logout", status_code=204)
    def logout(request: Request, response: Response):
        if not origin or request.headers.get("origin") != origin:
            raise HTTPException(403, "요청 주소를 확인해 주세요.")
        # 탭 context는 확인하지 않는다. 다른 탭에서 계정이 바뀐 뒤에도 이 브라우저의 로그인은 지울 수 있어야 한다
        token = request.cookies.get(LOGIN)
        if token and postgres:
            sessions.sign_out(token)
        response.delete_cookie(LOGIN, secure=secure, httponly=True)
        response.delete_cookie(VERIFIER, path=CALLBACK, secure=secure, httponly=True)
        response.headers.update(NO_STORE)

    return resolve
