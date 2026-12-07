"""Who is calling, what are they allowed to do, and how much may they ask for.

Four separate ideas, kept in separate pieces so each can be tested alone:

* authentication: prove who you are (password -> signed token -> token on every request)
* authorisation: the role decides what you may do (viewer < planner < approver)
* abuse limits: request rate and request size
* response headers that make browsers safer

Nothing here knows about scenarios or planning.
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import IntEnum
from typing import Any, Callable

import jwt
from fastapi import Request, Security
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from copilot.web_common import ApiError, error_body

# ---- settings ----------------------------------------------------------------


@dataclass
class SecuritySettings:
    """Every limit in one place, with safe defaults. Tests pass small values; a deployment sets environment variables."""

    jwt_secret: str | None = None
    token_minutes: int = 30
    max_body_bytes: int = 1_048_576  # 1 MiB: the biggest legitimate request is a scenario with a few dozen changes
    ip_per_minute: int = 300  # all requests from one address
    login_per_minute: int = 10  # login attempts from one address
    login_failures: int = 5  # wrong passwords for one username ...
    login_failure_window: int = 300  # ... within this many seconds locks that username for the rest of the window
    chat_per_minute: int = 6  # assistant questions per user (each one occupies the local model for a long time)
    metrics_token: str | None = None  # bearer token for /metrics; unset means /metrics does not exist
    allow_private_webhooks: bool = False  # development only: lets a webhook point at localhost
    token_clock: Callable[[], datetime] | None = None  # for tests
    limiter_clock: Callable[[], float] | None = None  # for tests

    @classmethod
    def from_env(cls) -> "SecuritySettings":
        def number(name: str, default: int) -> int:
            return int(os.environ.get(name, default))

        return cls(
            jwt_secret=os.environ.get("COPILOT_JWT_SECRET"),
            metrics_token=os.environ.get("METRICS_TOKEN") or None,
            token_minutes=number("COPILOT_TOKEN_MINUTES", cls.token_minutes),
            max_body_bytes=number("COPILOT_MAX_BODY_BYTES", cls.max_body_bytes),
            ip_per_minute=number("COPILOT_RATE_IP_PER_MINUTE", cls.ip_per_minute),
            login_per_minute=number("COPILOT_RATE_LOGIN_PER_MINUTE", cls.login_per_minute),
            chat_per_minute=number("COPILOT_RATE_CHAT_PER_MINUTE", cls.chat_per_minute),
            allow_private_webhooks=os.environ.get("COPILOT_ALLOW_PRIVATE_WEBHOOKS") == "1",
        )


def clean_for_log(text: str, limit: int = 120) -> str:
    """Text from a client goes into the audit log. Control characters (a newline can forge a second log line) become '?',
    and the length is capped so nobody can fill the table with one huge value."""
    return "".join("?" if ord(c) < 32 or ord(c) == 127 else c for c in text)[:limit]


# ---- roles -------------------------------------------------------------------


class Role(IntEnum):
    """Higher number = more power. A role can do everything the roles below it can."""

    viewer = 1  # read plans, scenarios, comparisons
    planner = 2  # + create and change what-if scenarios, ask the assistant
    approver = 3  # + commit to the baseline, refresh it, webhooks, read the audit logs

    @classmethod
    def parse(cls, text: str) -> "Role":
        try:
            return cls[text]
        except KeyError:
            raise ValueError(f"unknown role {text!r}; use one of: {', '.join(r.name for r in cls)}") from None


@dataclass(frozen=True)
class Principal:
    """The authenticated caller, as the server knows them (never as the client claims)."""

    username: str
    role: Role


# ---- passwords ---------------------------------------------------------------
# scrypt from the standard library: memory-hard (expensive for an attacker's graphics cards), salted, no extra
# dependency. The cost settings live inside each stored hash, so they can be raised later without breaking old users.

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128  # a cap, so nobody can make us hash a megabyte of text
USERNAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,38}$")


def hash_password(password: str) -> str:
    check_password_rules(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# A real hash of a random password nobody knows. Used when the username does not exist, so "no such user" costs the
# same time as "wrong password" and response timing cannot be used to find out which usernames exist.
@functools.cache
def _decoy_hash() -> str:
    return hash_password(secrets.token_urlsafe(24))


def spend_time_like_a_password_check(password: str) -> None:
    verify_password(password, _decoy_hash())


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"password must be at most {MAX_PASSWORD_LENGTH} characters")


def check_username_rules(username: str) -> None:
    if not USERNAME_PATTERN.fullmatch(username):
        raise ValueError("username must be 2-39 characters: lower-case letters, digits, dot, dash, underscore")


# ---- tokens ------------------------------------------------------------------

ALGORITHM = "HS256"  # pinned: the token never gets to say which algorithm checks it (blocks the alg=none trick)
ISSUER = "copilot-api"
MIN_SECRET_LENGTH = 32


class TokenError(Exception):
    pass


class TokenService:
    def __init__(self, secret: str, lifetime_minutes: int = 30, clock: Callable[[], datetime] | None = None) -> None:
        if len(secret) < MIN_SECRET_LENGTH:
            raise RuntimeError(
                f"COPILOT_JWT_SECRET must be at least {MIN_SECRET_LENGTH} characters. "
                'Make one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        self._secret = secret
        self.lifetime = timedelta(minutes=lifetime_minutes)
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def issue(self, username: str) -> str:
        """The token carries only WHO. The role is looked up fresh on every request, so changing a role or
        disabling a user takes effect immediately instead of when the token expires."""
        now = self._clock()
        claims = {"sub": username, "iss": ISSUER, "iat": now, "exp": now + self.lifetime, "jti": secrets.token_hex(8)}
        return jwt.encode(claims, self._secret, algorithm=ALGORITHM)

    def read(self, token: str) -> str:
        """Return the username, or raise TokenError (bad signature, expired, wrong issuer, missing claims...)."""
        try:
            # PyJWT checks exp against the real clock; our clock is only for tests, so for those we check exp ourselves.
            claims: dict[str, Any] = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],
                issuer=ISSUER,
                options={"require": ["exp", "iat", "sub", "iss"], "verify_exp": False, "verify_iat": False},
            )
        except jwt.PyJWTError as exc:
            raise TokenError(type(exc).__name__) from exc
        now = self._clock().timestamp()
        if now >= float(claims["exp"]):
            raise TokenError("ExpiredSignatureError")
        if float(claims["iat"]) > now + 60:  # issued in the future: a forged or badly-clocked token
            raise TokenError("ImmatureSignatureError")
        subject = claims["sub"]
        if not isinstance(subject, str) or not subject:
            raise TokenError("bad subject")
        return subject


# ---- the role gate on each route ---------------------------------------------

_bearer = HTTPBearer(auto_error=False, description="Log in at POST /auth/login and send the token as 'Bearer <token>'")


def require_role(minimum: Role):
    """A FastAPI dependency: the route runs only for a logged-in user whose role is at least `minimum`.

    Not logged in or bad token -> 401. Logged in but too weak a role -> 403 (and it goes in the security log).
    The role is attached to the function so a test can list every route and what it demands.
    """

    def dependency(request: Request, credentials: HTTPAuthorizationCredentials | None = Security(_bearer)) -> Principal:
        gate: Gate = request.app.state.gate
        principal = gate.authenticate(request, credentials.credentials if credentials else None)
        if principal.role < minimum:
            gate.record(
                "access_denied", principal.username, f"{request.method} {request.url.path}: needs {minimum.name}, has {principal.role.name}"
            )
            raise ApiError(403, "forbidden", f"this needs the {minimum.name} role")
        request.state.principal = principal
        return principal

    dependency.required_role = minimum  # type: ignore[attr-defined]
    return dependency


class Gate:
    """Glue between the routes and the pieces that know how to check a token, find a user and write the security log."""

    def __init__(
        self,
        tokens: TokenService,
        find_user: Callable[[str], Any],
        record: Callable[[str, str, str], None],
    ) -> None:
        self.tokens = tokens
        self._find_user = find_user
        self.record = record

    def authenticate(self, request: Request, token: str | None) -> Principal:
        if not token:
            raise ApiError(401, "unauthorized", "log in first: send an Authorization: Bearer <token> header")
        try:
            username = self.tokens.read(token)
        except TokenError:
            raise ApiError(401, "unauthorized", "the token is invalid or has expired; log in again") from None
        user = self._find_user(username)
        if user is None or not user.active:
            raise ApiError(401, "unauthorized", "the token is invalid or has expired; log in again")
        return Principal(user.username, Role.parse(user.role))


# ---- rate limiting -------------------------------------------------------------


class RateLimiter:
    """Sliding window, in memory: at most `limit` hits per `window` seconds for each key.

    In memory means per process: with several API servers each keeps its own count, and a restart forgets
    everything. Fine for one server; a shared store (Redis) would be the next step.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = 10_000) -> None:
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def check(self, key: str, limit: int, window: float) -> float:
        """Count this hit. Returns 0 if allowed, otherwise the seconds to wait."""
        now = self._clock()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= window:
            hits.popleft()
        if len(hits) >= limit:
            return max(0.001, window - (now - hits[0]))
        hits.append(now)
        if len(self._hits) > self._max_keys:  # an attacker inventing keys must not grow memory forever
            self._forget_idle(now, window)
        return 0.0

    def peek(self, key: str, limit: int, window: float) -> float:
        """Like check, but does not count a hit. Used to refuse before doing expensive work."""
        now = self._clock()
        hits = self._hits.get(key)
        if not hits:
            return 0.0
        while hits and now - hits[0] >= window:
            hits.popleft()
        return max(0.001, window - (now - hits[0])) if len(hits) >= limit else 0.0

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)

    def _forget_idle(self, now: float, window: float) -> None:
        for key in [k for k, h in self._hits.items() if not h or now - h[-1] >= window]:
            del self._hits[key]


def too_many(wait_seconds: float) -> ApiError:
    seconds = int(wait_seconds) + 1
    return ApiError(429, "rate_limited", f"too many requests; try again in {seconds} seconds", headers={"Retry-After": str(seconds)})


# ---- ASGI middleware (they work on raw requests, before FastAPI) ----------------


class RequestLimits:
    """Refuse oversized request bodies and count requests per client address.

    The size is checked twice: from the Content-Length header (cheap, rejects at once) and again while the body
    streams in, because a client can lie about the header or send chunked data with no header at all.
    """

    def __init__(self, app, max_body_bytes: int, limiter: RateLimiter, per_minute: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.limiter = limiter
        self.per_minute = per_minute

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        client = (scope.get("client") or ("unknown", 0))[0]
        wait = self.limiter.check(f"ip:{client}", self.per_minute, 60)
        if wait:
            await self._refuse(send, 429, "rate_limited", f"too many requests; try again in {int(wait) + 1} seconds", {"retry-after": str(int(wait) + 1)})
            return

        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > self.max_body_bytes
            except ValueError:
                await self._refuse(send, 400, "bad_request", "Content-Length is not a number")
                return
            if too_big:
                await self._refuse(send, 413, "payload_too_large", f"the request body may be at most {self.max_body_bytes} bytes")
                return

        received = 0
        exceeded = False
        replaced = False

        async def counting_receive():
            nonlocal received, exceeded
            if exceeded:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    # Stop feeding the app. Whatever it answers (FastAPI turns a cut-off body into a 400) is replaced by
                    # our 413 below.
                    exceeded = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            nonlocal replaced
            if not exceeded:
                await send(message)
            elif not replaced:
                replaced = True
                await self._refuse(send, 413, "payload_too_large", f"the request body may be at most {self.max_body_bytes} bytes")

        try:
            await self.app(scope, counting_receive, guarded_send)
        except Exception:
            if not exceeded:
                raise
        if exceeded and not replaced:
            await self._refuse(send, 413, "payload_too_large", f"the request body may be at most {self.max_body_bytes} bytes")

    @staticmethod
    async def _refuse(send, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        response = JSONResponse(status_code=status, content=error_body(code, message), headers=headers)
        await response({"type": "http", "headers": []}, _no_receive, send)


async def _no_receive():  # never called: JSONResponse only sends
    return {"type": "http.disconnect"}


UI_CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


class SecurityHeaders:
    """Headers that tell browsers to be careful. The strict content policy applies to our own web page only
    (the /docs page loads its scripts from a CDN, which the policy would block)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        is_ui = path == "/" or path.startswith("/ui")

        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                extra = {
                    b"x-content-type-options": b"nosniff",
                    b"x-frame-options": b"DENY",
                    b"referrer-policy": b"no-referrer",
                }
                if is_ui:
                    extra[b"content-security-policy"] = UI_CSP.encode()
                    extra[b"cache-control"] = b"no-cache"  # always ask the server whether the page changed (an old script would not match a new page)
                elif not path.startswith("/docs") and path != "/openapi.json":
                    extra[b"cache-control"] = b"no-store"  # API answers are per-user: never keep them in a shared cache
                present = {k.lower() for k, _ in headers}
                headers.extend((k, v) for k, v in extra.items() if k not in present)
            await send(message)

        await self.app(scope, receive, with_headers)
