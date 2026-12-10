"""Single-owner authentication for the hosted Arya application."""

import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from html import escape
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.requests import HTTPConnection


ACCESS_COOKIE = "__Host-arya-access"
REFRESH_COOKIE = "__Host-arya-refresh"
ACCESS_SECONDS = 15 * 60
SESSION_SECONDS = 7 * 24 * 60 * 60
LOGIN_WINDOW = 5 * 60
LOGIN_LIMIT = 6
MAX_SESSIONS = 32
PUBLIC_ROUTES = {
    ("GET", "/healthz"), ("GET", "/auth/login"), ("POST", "/auth/login"),
    ("POST", "/auth/refresh"), ("POST", "/auth/logout"),
}


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


@dataclass(frozen=True)
class Session:
    access_digest: bytes
    access_deadline: float
    refresh_deadline: float


class OnlineAuth:
    """Keep bounded, revocable sessions in the single online worker."""

    def __init__(self):
        self.origin = ""
        self.host = ""
        self.password_digest = b""
        self.sessions: dict[bytes, Session] = {}
        self.failed_logins: deque[float] = deque()
        self.lock = threading.Lock()

    def configure(self):
        password = os.environ.get("ARYA_ONLINE_PASSWORD", "")
        origin = os.environ.get("ARYA_ONLINE_ORIGIN", "").rstrip("/")
        parsed = urlsplit(origin)
        if len(password) < 12 or len(password.encode("utf-8")) > 256:
            raise RuntimeError("Configure ARYA_ONLINE_PASSWORD with a unique passphrase of at least 12 characters.")
        if (
            parsed.scheme != "https" or not parsed.hostname
            or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
        ):
            raise RuntimeError("Set ARYA_ONLINE_ORIGIN to the app's public HTTPS origin.")
        self.origin = origin
        self.host = parsed.netloc.lower()
        self.password_digest = _digest(password)

    def _issue(self, now: float, deadline: float) -> tuple[str, str, int, int]:
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        access_deadline = min(now + ACCESS_SECONDS, deadline)
        self.sessions[_digest(refresh)] = Session(_digest(access), access_deadline, deadline)
        return access, refresh, int(access_deadline - now), int(deadline - now)

    def login(self, password: str) -> tuple[int, tuple[str, str, int, int] | None]:
        with self.lock:
            now = time.monotonic()
            while self.failed_logins and self.failed_logins[0] <= now - LOGIN_WINDOW:
                self.failed_logins.popleft()
            if len(self.failed_logins) >= LOGIN_LIMIT:
                return 429, None
            if not hmac.compare_digest(_digest(password), self.password_digest):
                self.failed_logins.append(now)
                return 401, None
            self.failed_logins.clear()
            self.sessions = {key: session for key, session in self.sessions.items() if session.refresh_deadline > now}
            if len(self.sessions) >= MAX_SESSIONS:
                del self.sessions[next(iter(self.sessions))]
            return 200, self._issue(now, now + SESSION_SECONDS)

    def can_access(self, token: str | None) -> bool:
        if not token:
            return False
        digest = _digest(token)
        with self.lock:
            now = time.monotonic()
            return any(
                session.access_deadline > now and hmac.compare_digest(session.access_digest, digest)
                for session in self.sessions.values()
            )

    def rotate(self, token: str | None) -> tuple[str, str, int, int] | None:
        if not token:
            return None
        with self.lock:
            session = self.sessions.pop(_digest(token), None)
            now = time.monotonic()
            if session and session.refresh_deadline > now:
                return self._issue(now, session.refresh_deadline)
            return None

    def revoke(self, access: str | None, refresh: str | None):
        with self.lock:
            if refresh:
                self.sessions.pop(_digest(refresh), None)
            if access:
                digest = _digest(access)
                self.sessions = {
                    key: session for key, session in self.sessions.items()
                    if not hmac.compare_digest(session.access_digest, digest)
                }


def _write_cookies(response: Response, tokens: tuple[str, str, int, int]) -> Response:
    access, refresh, access_age, refresh_age = tokens
    for name, value, age in ((ACCESS_COOKIE, access, access_age), (REFRESH_COOKIE, refresh, refresh_age)):
        response.set_cookie(name, value, max_age=age, secure=True, httponly=True, samesite="strict", path="/")
    return response


def _clear_cookies(response: Response) -> Response:
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        response.delete_cookie(name, secure=True, httponly=True, samesite="strict", path="/")
    return response


def _login_page(origin: str, message: str = "", status: int = 200) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Arya sign in</title><style>
body{{margin:0;background:#111827;color:#f9fafb;font:1rem system-ui;min-height:100vh;display:grid;place-items:center}}
main{{width:min(24rem,90vw);padding:1.5rem;box-sizing:border-box}}
label,input,button{{display:block;width:100%;box-sizing:border-box}}
input,button{{padding:.75rem;margin-top:.55rem;border-radius:.5rem;border:1px solid #9ca3af;font:inherit}}
button{{background:#dbeafe;color:#172554;font-weight:600;cursor:pointer}}
p{{color:#fda4af}}</style></head><body><main><h1>Sign in to Arya</h1>
<p role="alert">{escape(message)}</p>
<form method="post" action="{escape(origin, quote=True)}/auth/login">
<label for="password">Password</label>
<input id="password" name="password" type="password" autocomplete="current-password" required maxlength="256">
<button type="submit">Sign in</button></form></main></body></html>""", status_code=status)


router = APIRouter()


@router.get("/healthz", include_in_schema=False)
def health():
    return {"status": "ok"}


@router.get("/auth/login", include_in_schema=False)
def login_page(request: Request):
    return _login_page(request.app.state.online_auth.origin)


@router.post("/auth/login", include_in_schema=False)
async def login(request: Request):
    auth = request.app.state.online_auth
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 2048:
            return _login_page(auth.origin, "Invalid sign-in request.", 400)
        body.extend(chunk)
    try:
        values = parse_qs(body.decode("utf-8"), max_num_fields=1)
        password, = values["password"]
    except (ValueError, KeyError):
        return _login_page(auth.origin, "Enter the password.", 400)
    status, tokens = auth.login(password)
    if tokens is None:
        message = "Try again in five minutes." if status == 429 else "Incorrect password."
        response = _login_page(auth.origin, message, status)
        if status == 429:
            response.headers["Retry-After"] = str(LOGIN_WINDOW)
        return response
    auth.revoke(request.cookies.get(ACCESS_COOKIE), request.cookies.get(REFRESH_COOKIE))
    return _write_cookies(RedirectResponse("/", status_code=303), tokens)


@router.post("/auth/refresh", include_in_schema=False)
def refresh(request: Request):
    tokens = request.app.state.online_auth.rotate(request.cookies.get(REFRESH_COOKIE))
    if tokens is None:
        return JSONResponse({"detail": "Sign in again."}, status_code=401)
    return _write_cookies(Response(status_code=204), tokens)


@router.post("/auth/logout", include_in_schema=False)
def logout(request: Request):
    request.app.state.online_auth.revoke(request.cookies.get(ACCESS_COOKIE), request.cookies.get(REFRESH_COOKIE))
    return _clear_cookies(RedirectResponse("/auth/login", status_code=303))


class OnlineAuthMiddleware:
    def __init__(self, app, auth: OnlineAuth):
        self.app = app
        self.auth = auth

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in {"http", "websocket"}:
            return await self.app(scope, receive, send)
        connection = HTTPConnection(scope)
        access = connection.cookies.get(ACCESS_COOKIE)
        host_matches = connection.headers.get("host", "").lower() == self.auth.host
        if kind == "websocket":
            def allowed():
                return (
                    host_matches and bool(self.auth.origin)
                    and connection.headers.get("origin") == self.auth.origin
                    and self.auth.can_access(access)
                )
            if not allowed():
                return await send({"type": "websocket.close", "code": 4401})
            closed = False

            async def guarded_send(message):
                nonlocal closed
                if not closed:
                    if allowed():
                        await send(message)
                    else:
                        closed = True
                        await send({"type": "websocket.close", "code": 4401})

            return await self.app(scope, receive, guarded_send)

        async def private_send(message):
            if message["type"] == "http.response.start":
                headers = [(key, value) for key, value in message.get("headers", []) if key != b"cache-control"]
                message["headers"] = headers + [
                    (b"cache-control", b"no-store"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"strict-transport-security", b"max-age=31536000"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"content-security-policy", b"default-src 'self'; style-src 'self' 'unsafe-inline'; "
                     b"img-src 'self' data: blob: https:; media-src 'self' data: blob:; "
                     b"frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"),
                ]
            await send(message)

        method, path = scope["method"], scope["path"]
        if not self.auth.origin:
            response = JSONResponse({"detail": "Online authentication is not configured."}, status_code=503)
        elif not host_matches and (method, path) != ("GET", "/healthz"):
            response = JSONResponse({"detail": "Invalid host."}, status_code=400)
        elif method not in {"GET", "HEAD", "OPTIONS"} and connection.headers.get("origin") != self.auth.origin:
            response = JSONResponse({"detail": "Invalid request origin."}, status_code=403)
        elif (method, path) in PUBLIC_ROUTES or self.auth.can_access(access):
            return await self.app(scope, receive, private_send)
        elif method in {"GET", "HEAD"} and not path.startswith(("/api/", "/ws/")) and (
            path == "/" or "text/html" in connection.headers.get("accept", "")
        ):
            site = connection.headers.get("sec-fetch-site", "none")
            tokens = self.auth.rotate(connection.cookies.get(REFRESH_COOKIE)) if site in {"same-origin", "none"} else None
            response = (
                _write_cookies(RedirectResponse("/", status_code=303), tokens) if tokens
                else RedirectResponse("/auth/login", status_code=303)
            )
        else:
            response = JSONResponse({"detail": "Sign in required."}, status_code=401)
        return await response(scope, receive, private_send)
