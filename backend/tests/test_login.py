"""S10. 외부 OAuth 응답만 대체하고 로컬 PostgreSQL에서 실제 쿠키와 기록 격리를 확인한다."""
import base64
import hashlib
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

from backend.app.api import COOKIE, auth
from backend.app.api.live import create_live_app
from backend.app.services.sessions import PostgresSessions
from backend.tests import test_db

ORIGIN = "https://proofit.example"
HEADERS = {"Origin": ORIGIN}
WORKS = "/api/users/guest/works"
ME = "/api/auth/me"


@unittest.skipUnless(test_db.LOCAL, "로컬 PostgreSQL 필요")
class LoginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_db.setUpModule()
        cls.addClassCleanup(test_db.tearDownModule)

    def setUp(self):
        test_db.clear()
        self.enterContext(patch.dict(os.environ, DATABASE_URL=test_db.URL, COOKIE_SECURE="1",
                                     SUPABASE_URL="https://project.supabase.co", SUPABASE_PUBLISHABLE_KEY="test",
                                     PROOFIT_APP_ORIGIN=ORIGIN))
        self.app = create_live_app()
        self.client = self.enterContext(TestClient(self.app, base_url=ORIGIN, follow_redirects=False))
        self.other = TestClient(self.app, base_url=ORIGIN, follow_redirects=False)
        self.addCleanup(self.other.close)
        self.uid = uuid4()

    def sign_in(self, client, uid):
        start = client.post("/api/auth/google", headers=HEADERS)
        url = urlsplit(start.json()["url"])
        self.assertEqual((url.netloc, url.path), ("project.supabase.co", "/auth/v1/authorize"))
        params = parse_qs(url.query)
        verifier = client.cookies[auth.VERIFIER]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(params["code_challenge"], [challenge])
        self.assertEqual(params["redirect_to"], [ORIGIN + auth.CALLBACK])
        self.assertNotIn(verifier, start.text)

        def provider(request):
            self.assertEqual(request.headers["apikey"], "test")
            if request.url.path.endswith("/token"):
                import json
                self.assertEqual(json.loads(request.content), {"auth_code": "valid", "code_verifier": verifier})
                return httpx.Response(200, json={"access_token": "only-for-server"})
            self.assertEqual(request.headers["authorization"], "Bearer only-for-server")
            return httpx.Response(200, json={"id": str(uid), "email": "tester@example.org", "email_confirmed_at": "ok"})

        original = httpx.Client
        with patch.object(auth.httpx, "Client", side_effect=lambda **kw: original(transport=httpx.MockTransport(provider), **kw)):
            done = client.get(auth.CALLBACK + "?code=valid")
        self.assertEqual(done.headers["location"], "/?login=success")
        self.assertNotIn(auth.VERIFIER, client.cookies)
        cookie = done.headers["set-cookie"].lower()
        for flag in ("httponly", "secure", "samesite=lax"):
            self.assertIn(flag, cookie)
        self.assertNotIn("only-for-server", cookie)
        self.assertNotIn(str(uid), cookie)
        me = client.get(ME)
        self.assertEqual(me.json()["label"], "te***@example.org")
        self.assertEqual(me.headers["cache-control"], "no-store")
        return me.json()["context"]

    def test_device_logout_and_guest_separation(self):
        c = self.client
        c.post("/api/session")
        c.post(WORKS + "/til", json={"title": "guest", "text": "guest"})
        ctx = self.sign_in(c, self.uid)
        self.assertEqual(c.get(WORKS).json(), [])
        self.assertEqual(c.delete("/api/session").status_code, 409)
        self.assertEqual(c.post(WORKS + "/til", json={"title": "mine", "text": "mine"}).status_code, 200)
        self.assertEqual(c.get(WORKS, headers={"X-Proofit-Context": "guest"}).status_code, 401)
        self.sign_in(self.other, self.uid)
        self.assertEqual(self.other.get(WORKS).json()[0]["title"], "mine")
        stolen = c.cookies[auth.LOGIN]
        self.assertEqual(c.post("/api/auth/logout", headers=HEADERS).status_code, 204)
        self.assertEqual(c.get(WORKS).json()[0]["title"], "guest")
        self.assertEqual(c.get(WORKS, headers={"X-Proofit-Context": ctx}).status_code, 401)
        c.cookies.set(auth.LOGIN, stolen)
        self.assertIsNone(c.get(ME).json()["label"])
        self.assertEqual(self.other.get(WORKS).json()[0]["title"], "mine")
        self.sign_in(self.other, uuid4())
        self.assertEqual(self.other.get(WORKS).json(), [])
        self.sign_in(self.other, self.uid)
        self.assertEqual(self.other.get(WORKS).json()[0]["title"], "mine")

    def test_forged_guest_cookie_and_expired_device(self):
        self.sign_in(self.client, self.uid)
        self.other.cookies.set(COOKIE, "member:" + str(self.uid))
        self.assertEqual(self.other.get(WORKS).status_code, 401)
        self.other.delete("/api/session")
        self.assertEqual(self.client.get(WORKS).status_code, 200)
        with test_db.POOL.connection() as conn:
            conn.execute("update account_logins set expires_at=now()")
        self.assertEqual(self.client.get(WORKS).status_code, 401)

    def test_restart_keeps_only_the_signed_in_workspace(self):
        self.sign_in(self.client, self.uid)
        self.client.post(WORKS + "/til", json={"title": "saved", "text": "analysis"})
        with TestClient(create_live_app(), base_url=ORIGIN, follow_redirects=False) as restarted:
            restarted.cookies.update(self.client.cookies)
            self.assertFalse(restarted.post("/api/session").json()["new"])
            self.assertEqual(restarted.get(WORKS).json()[0]["title"], "saved")
            self.assertEqual(restarted.post("/api/auth/logout", headers=HEADERS).status_code, 204)
            self.assertEqual(self.client.get(WORKS).status_code, 401)
            self.sign_in(restarted, self.uid)
            self.assertEqual(restarted.get(WORKS).json()[0]["title"], "saved")

    def test_unconfigured_guest_session(self):
        with patch.dict(os.environ, SUPABASE_PUBLISHABLE_KEY=""):
            with TestClient(create_live_app(), base_url=ORIGIN) as guest:
                self.assertFalse(guest.get(ME).json()["enabled"])
                self.assertEqual(guest.post("/api/auth/google", headers=HEADERS).status_code, 503)
                self.assertEqual(guest.post("/api/session").status_code, 200)
                self.assertEqual(guest.get(WORKS).json(), [])

    def test_sign_in_storage_failure_returns_to_app(self):
        """#84 리뷰: 로그인 저장이 실패하면 JSON 오류 대신 앱으로 돌아가 실패를 알린다."""
        c = self.client
        c.post("/api/auth/google", headers=HEADERS)
        with patch.object(auth, "_exchange", return_value=(self.uid, "te***@example.org")), \
                patch.object(PostgresSessions, "sign_in", side_effect=PoolTimeout("busy")):
            done = c.get(auth.CALLBACK + "?code=valid")
        self.assertEqual((done.status_code, done.headers["location"]), (303, "/?login=failed"))
        self.assertNotIn(auth.LOGIN, c.cookies)
        self.assertEqual(test_db.count("account_logins"), 0)

    def test_logout_works_from_a_stale_tab(self):
        """#84 리뷰: 다른 탭에서 다시 로그인해 context가 바뀌어도 이 브라우저의 로그인은 지울 수 있다."""
        old = self.sign_in(self.client, self.uid)
        self.sign_in(self.client, uuid4())
        self.assertEqual(self.client.post("/api/auth/logout",
                                          headers={**HEADERS, "X-Proofit-Context": old}).status_code, 204)
        self.assertNotIn(auth.LOGIN, self.client.cookies)
        self.assertEqual(test_db.count("account_logins"), 0)

    def test_stale_inbox_cannot_save_into_the_new_account(self):
        """#84 리뷰(P1): 받은 공고함을 연 뒤 다른 탭에서 계정이 바뀌면, 이전 화면의 저장·조회는 새 계정에 닿지 않는다."""
        from backend.app.api import greenhouse

        with TestClient(greenhouse.create_app(serverless=True), base_url=ORIGIN, follow_redirects=False) as inbox:
            old = self.sign_in(inbox, self.uid)
            new = self.sign_in(inbox, uuid4())  # 다른 탭에서 다른 계정으로 로그인해 쿠키가 바뀌었다
            stale = {"X-Proofit-Context": old}
            self.assertEqual(inbox.put("/api/users/guest/greenhouse/greenhouse-sample-1", headers=stale).status_code, 401)
            self.assertEqual(inbox.get("/api/users/guest/alerts", headers=stale).status_code, 401)
            self.assertEqual(inbox.get("/api/users/guest/alerts", headers={"X-Proofit-Context": new}).status_code, 200)

    def test_expired_logins_of_any_account_are_removed(self):
        """#84 리뷰: 로그아웃 없이 떠난 기기의 만료된 로그인 행은 다음 로그인 때 계정과 상관없이 지운다."""
        self.sign_in(self.other, uuid4())
        with test_db.POOL.connection() as conn:
            conn.execute("update account_logins set expires_at=now()")
        self.sign_in(self.client, self.uid)
        self.assertEqual(test_db.count("account_logins"), 1)

    def test_callback_failure_and_origin(self):
        c = self.client
        self.assertEqual(c.post("/api/auth/google", headers={"Origin": "https://other.example"}).status_code, 403)
        self.assertEqual(c.post("/api/auth/logout").status_code, 403)
        with patch.object(auth, "_exchange", side_effect=ValueError("invalid")) as exchange:
            c.get(auth.CALLBACK + "?code=forged")
            exchange.assert_not_called()
            c.post("/api/auth/google", headers=HEADERS)
            failed = c.get(auth.CALLBACK + "?code=invalid")
            self.assertEqual(failed.headers["location"], "/?login=failed")
            self.assertNotIn(auth.LOGIN, c.cookies)
            self.assertNotIn(auth.VERIFIER, c.cookies)
            self.assertEqual(test_db.count("account_logins"), 0)


class MaskTest(unittest.TestCase):
    def test_short_emails_are_not_fully_shown(self):
        """#84 리뷰: @ 앞이 짧아도 전체 주소가 표시명에 남지 않는다."""
        for email, label in (("tester@example.org", "te***@example.org"), ("abc@x.io", "ab***@x.io"),
                             ("ab@x.io", "a***@x.io"), ("a@x.io", "***@x.io")):
            self.assertEqual(auth._masked(email), label)
