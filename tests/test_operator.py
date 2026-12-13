import importlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt

from operator_auth import (
    GoogleOperatorAuth, LOGIN_AUDIENCE, LOGIN_COOKIE, OWNER_COOKIE,
    SESSION_AUDIENCE, SESSION_SECONDS, SITE_ORIGIN,
)


OWNER_EMAIL = "budai-fixture-owner@gmail.com"
CLIENT_ID = "12345-test-account.apps.googleusercontent.com"
TEST_SESSION_KEY = "fake_testing_key_unused_outside_tests_123456789"
GOOGLE_ISSUER = "https://accounts.google.com"


class OperatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        env = patch.dict(os.environ, {
            "BUDAI_HC_DB": str(Path(cls.tmp.name) / "test.db"),
            "BUDAI_PREVIEW_DIR": str(Path(cls.tmp.name) / "previews"),
            "BUDAI_EDGE_KEYS_JSON": json.dumps({"ropi-ccb3": "test-edge-key"}),
            "BUDAI_GOOGLE_CLIENT_ID": "",
            "BUDAI_SESSION_KEY": "",
        })
        env.start()
        cls.addClassCleanup(env.stop)
        cls.module = importlib.import_module("app")
        cls.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other_signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.auth = GoogleOperatorAuth(CLIENT_ID, TEST_SESSION_KEY, OWNER_EMAIL)
        self.auth.keys = Mock()
        self.auth.keys.get_signing_key.return_value = SimpleNamespace(key=self.signing_key.public_key())
        self.mock = patch.object(self.module, "operator_auth", self.auth)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.client = TestClient(self.module.app, base_url=SITE_ORIGIN)
        self.addCleanup(self.client.close)

    def google_token(self, nonce, signing_key=None, without=None, **overrides):
        claims = {"iss": GOOGLE_ISSUER, "aud": CLIENT_ID, "exp": int(time.time()) + 60, "sub": "google-user-id",
                  "email": OWNER_EMAIL, "email_verified": True, "nonce": nonce}
        claims.update(overrides)
        if without:
            claims.pop(without)
        return jwt.encode(claims, signing_key or self.signing_key, algorithm="RS256", headers={"kid": "test"})

    def begin_login(self):
        response = self.client.get("/operator")
        self.assertEqual(response.status_code, 200)
        self.assert_private(response)
        self.assertEqual(response.headers["Cross-Origin-Opener-Policy"], "same-origin-allow-popups")
        self.assertIn("https://accounts.google.com/gsi/client", response.text)
        self.assertIn(CLIENT_ID, response.text)
        self.assert_cookie_flags(response.headers["Set-Cookie"], LOGIN_COOKIE)
        self.assertNotIn(TEST_SESSION_KEY, response.text)
        return re.search(r'data-nonce="([\w-]+)"', response.text).group(1)

    def login(self, token, origin=SITE_ORIGIN):
        headers = {"Origin": origin} if origin is not None else {}
        return self.client.post("/operator/login", headers=headers, json={"credential": token})

    def assert_private(self, response):
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(response.headers["Vary"], "Cookie")

    def assert_cookie_flags(self, header, name):
        self.assertIn(name + "=", header)
        for flag in ("HttpOnly", "Secure", "Path=/", "SameSite=lax"):
            self.assertIn(flag.lower(), header.lower())
        self.assertNotIn("domain=", header.lower())

    def assert_public(self, response):
        self.assertEqual(response.status_code, 200)
        self.assert_private(response)
        for confidential in (
            "Open HC2", "Remark", "remark-dialog", "remark-open", "data-lan-hc2",
            "hc2ropitwo.usdollar.win", "hc2ropione.usdollar.win", "ropitwo.local:3004", "ropione.local:3004",
            "Budai Cam Deployment Map", "OPERATOR:START", "Sign in with Google", "accounts.google.com", OWNER_EMAIL,
        ):
            self.assertNotIn(confidential, response.text)
        for public in ("/api/status", "traffic-statistics", "station-ropione-ccb2", "BUDAI_BOXES_V1"):
            self.assertIn(public, response.text)

    def test_public_page_has_no_owner_controls_or_lan_link_code(self):
        self.assert_public(self.client.get("/"))
        self.assert_public(self.client.get("/", headers={"Cf-Access-Authenticated-User-Email": OWNER_EMAIL,
                                                        "Cf-Access-Jwt-Assertion": self.google_token("unused")}))
        self.assertEqual(self.client.get("/static/index.html").status_code, 404)
        self.assertEqual(self.client.get("/static/operator.html").status_code, 404)
        self.auth.keys.get_signing_key.assert_not_called()

    def test_verified_google_owner_gets_session_and_can_sign_out(self):
        nonce = self.begin_login()
        token = self.google_token(nonce, iss="accounts.google.com")
        login = self.login(token)
        self.assertEqual(login.status_code, 204)
        self.assert_private(login)
        added, removed = login.headers.get_list("Set-Cookie")
        self.assert_cookie_flags(added, OWNER_COOKIE)
        self.assert_cookie_flags(removed, LOGIN_COOKIE)
        self.assertIn(f"Max-Age={SESSION_SECONDS}", added)
        self.assertIn("Max-Age=0", removed)
        self.assertNotIn(token, login.headers["Set-Cookie"])
        self.assertIsNone(self.client.cookies.get(LOGIN_COOKIE))
        dashboard = self.client.get("/")
        self.assert_private(dashboard)
        for expected in ("Open HC2", "remark-dialog", "hc2ropitwo.usdollar.win", "hc2ropione.usdollar.win", "BUDAI_BOXES_V1", "Sign out"):
            self.assertIn(expected, dashboard.text)
        self.assertNotIn("Sign in with Google", dashboard.text)
        self.assertEqual(self.client.get("/operator", follow_redirects=False).status_code, 303)
        self.assertEqual(self.login(token).status_code, 403)
        self.assertEqual(self.client.post("/operator/logout").status_code, 403)
        logout = self.client.post("/operator/logout", headers={"Origin": SITE_ORIGIN}, follow_redirects=False)
        self.assertEqual(logout.status_code, 303)
        self.assert_private(logout)
        self.assert_cookie_flags(logout.headers.get_list("Set-Cookie")[0], OWNER_COOKIE)
        self.assertIsNone(self.client.cookies.get(OWNER_COOKIE))
        self.assert_public(self.client.get("/"))

    def test_rejects_bad_google_token_binding_nonce_account_and_origin(self):
        nonce = self.begin_login()
        token = self.google_token(nonce)
        for origin in (None, "null", "http://cam.usdollar.win", "https://other.test", "https://cam.usdollar.win/"):
            self.assertEqual(self.login(token, origin=origin).status_code, 403)
        self.assertIsNone(self.client.cookies.get(OWNER_COOKIE))
        self.auth.keys.get_signing_key.assert_not_called()
        for credential in (
            "malformed", self.google_token(nonce, signing_key=self.other_signing_key),
            self.google_token(nonce, aud="another-client"), self.google_token(nonce, aud=[CLIENT_ID]),
            self.google_token(nonce, iss="https://fake-accounts.test"), self.google_token(nonce, exp=1),
            self.google_token(nonce, without="exp"), self.google_token(nonce, email="another@gmail.com"),
            self.google_token(nonce, email=OWNER_EMAIL.upper()), self.google_token(nonce, email_verified=False),
            self.google_token(nonce, email_verified="true"), self.google_token(nonce, without="nonce"),
            self.google_token("different-nonce"), self.google_token("é"), self.google_token(nonce, sub=""),
        ):
            blocked = self.login(credential)
            self.assertEqual(blocked.status_code, 403)
            self.assert_private(blocked)
            self.assertIsNone(self.client.cookies.get(OWNER_COOKIE))
        self.assert_public(self.client.get("/"))

    def test_root_does_not_accept_tampered_expired_or_challenge_cookie(self):
        nonce = self.begin_login()
        challenge = self.client.cookies.get(LOGIN_COOKIE)
        self.client.cookies.clear()
        self.assertEqual(self.login(self.google_token(nonce)).status_code, 403)
        now = int(time.time())
        expired = jwt.encode({"iss": SITE_ORIGIN, "aud": SESSION_AUDIENCE, "sub": "user",
                              "iat": now - 120, "exp": now - 1, "email": OWNER_EMAIL}, TEST_SESSION_KEY, algorithm="HS256")
        for cookie in ("broken", challenge, expired):
            self.assert_public(self.client.get("/", headers={"Cookie": f"{OWNER_COOKIE}={cookie}"}))
        foreign_nonce = jwt.encode({"iss": SITE_ORIGIN, "aud": LOGIN_AUDIENCE, "sub": nonce,
                                    "iat": now, "exp": now + 300}, "z" * 43, algorithm="HS256")
        self.client.cookies.set(LOGIN_COOKIE, foreign_nonce)
        self.assertEqual(self.login(self.google_token(nonce)).status_code, 403)

    def test_loading_login_again_replaces_the_challenge(self):
        original = self.begin_login()
        refreshed = self.begin_login()
        self.assertNotEqual(original, refreshed)
        self.assertEqual(self.login(self.google_token(original)).status_code, 403)
        self.assertEqual(self.login(self.google_token(refreshed)).status_code, 204)

    def test_bad_request_and_missing_config_fail_closed(self):
        origin = {"Origin": SITE_ORIGIN}
        bad = self.client.post("/operator/login", headers=origin, json={"credential": "x" * 16_384})
        self.assertEqual(bad.status_code, 413)
        bad = self.client.post("/operator/login", headers={**origin, "Content-Type": "application/json"}, content="{")
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.post("/operator/login", headers=origin).status_code, 415)
        for unconfigured in (
            GoogleOperatorAuth("", TEST_SESSION_KEY, OWNER_EMAIL),
            GoogleOperatorAuth(CLIENT_ID, "", OWNER_EMAIL),
            GoogleOperatorAuth(CLIENT_ID, TEST_SESSION_KEY, ""),
        ):
            with patch.object(self.module, "operator_auth", unconfigured):
                response = self.client.get("/operator")
                self.assertEqual(response.status_code, 503)
                self.assert_private(response)
                self.assert_public(self.client.get("/"))

    def test_public_status_preview_and_existing_edge_key(self):
        edge = {"X-API-Key": "test-edge-key"}
        event_id = "edge-test-event"
        report = {"source_id": "ropi-ccb3", "event_id": event_id, "observed_at": int(time.time()),
                  "a_to_b": 2, "b_to_a": 3, "a_to_b_delta": 2, "b_to_a_delta": 3, "people": 1, "fps": 19}
        self.assertEqual(self.client.post("/api/edge/report", json=report).status_code, 401)
        self.assertEqual(self.client.post("/api/edge/report", json=report, headers=edge).status_code, 200)
        jpeg = b"\xff\xd8\xff\xd9"
        params = {"source_id": "ropi-ccb3", "event_id": event_id}
        self.assertEqual(self.client.post("/api/edge/preview", params=params, headers=edge, content=jpeg).status_code, 200)
        preview = self.client.get("/api/preview/ropi-ccb3.jpg")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.content, jpeg)
        status = self.client.get("/api/status")
        self.assertEqual(status.json()["combined"]["total"], 5)
        self.assertNotIn("hc2ropi", status.text)


if __name__ == "__main__":
    unittest.main()
