"""Google Identity Services verification and short-lived Budai owner sessions."""

from __future__ import annotations

import hmac
import os
import re
import secrets
import time

import jwt


SITE_ORIGIN = "https://cam.usdollar.win"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
GOOGLE_JWKS = "https://www.googleapis.com/oauth2/v3/certs"
CLIENT_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com")
SESSION_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{43,}")
LOGIN_COOKIE = "__Host-budai-login"
OWNER_COOKIE = "__Host-budai-owner"
LOGIN_SECONDS = 5 * 60
SESSION_SECONDS = 30 * 60
LOGIN_AUDIENCE = "budai-google-login"
SESSION_AUDIENCE = "budai-owner-session"


class GoogleOperatorAuth:
    def __init__(self, client_id: str, session_key: str, owner_email: str) -> None:
        self.client_id = client_id
        self._session_key = session_key
        self._owner_email = owner_email
        self.keys: jwt.PyJWKClient | None = None
        if (
            owner_email.endswith("@gmail.com")
            and CLIENT_ID_PATTERN.fullmatch(client_id)
            and SESSION_KEY_PATTERN.fullmatch(session_key)
        ):
            self.keys = jwt.PyJWKClient(GOOGLE_JWKS, timeout=3)

    @classmethod
    def from_environment(cls) -> GoogleOperatorAuth:
        return cls(
            os.environ.get("BUDAI_GOOGLE_CLIENT_ID", ""),
            os.environ.get("BUDAI_SESSION_KEY", ""),
            os.environ.get("BUDAI_OWNER_EMAIL", "").strip(),
        )

    @property
    def configured(self) -> bool:
        return self.keys is not None

    def create_challenge(self) -> tuple[str, str]:
        nonce = secrets.token_urlsafe(32)
        return nonce, self._seal(LOGIN_AUDIENCE, nonce, LOGIN_SECONDS)

    def authenticate(self, credential: str, challenge_cookie: str | None) -> str | None:
        challenge = self._unseal(challenge_cookie, LOGIN_AUDIENCE)
        keys = self.keys
        if challenge is None or keys is None:
            return None
        try:
            header = jwt.get_unverified_header(credential)
            key_id = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(key_id, str) or not key_id:
                return None
            key = keys.get_signing_key(key_id)
            identity = jwt.decode(
                credential, key.key, algorithms=["RS256"], issuer=GOOGLE_ISSUERS, audience=self.client_id,
                options={"require": ["iss", "aud", "exp", "sub", "nonce", "email", "email_verified"],
                         "strict_aud": True},
            )
        except (jwt.PyJWTError, OSError, ValueError):
            return None
        nonce = identity["nonce"]
        if (identity["email"] != self._owner_email or identity["email_verified"] is not True
            or not isinstance(nonce, str) or not nonce.isascii() or not hmac.compare_digest(nonce, challenge["sub"])
            or not identity["sub"]):
            return None
        return self._seal(SESSION_AUDIENCE, identity["sub"], SESSION_SECONDS, email=self._owner_email)

    def has_owner_session(self, session_cookie: str | None) -> bool:
        identity = self._unseal(session_cookie, SESSION_AUDIENCE)
        return identity is not None and identity.get("email") == self._owner_email

    def _seal(self, audience: str, subject: str, seconds: int, **claims: str) -> str:
        now = int(time.time())
        return jwt.encode({"iss": SITE_ORIGIN, "aud": audience, "sub": subject,
                           "iat": now, "exp": now + seconds, **claims}, self._session_key, algorithm="HS256")

    def _unseal(self, cookie: str | None, audience: str) -> dict | None:
        if not self.configured or not cookie:
            return None
        try:
            return jwt.decode(cookie, self._session_key, algorithms=["HS256"], issuer=SITE_ORIGIN,
                              audience=audience, options={"require": ["iss", "aud", "sub", "iat", "exp"],
                                                          "strict_aud": True})
        except (jwt.PyJWTError, ValueError):
            return None
