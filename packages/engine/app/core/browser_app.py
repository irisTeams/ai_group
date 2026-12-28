"""Serve the same production UI as Electron from one local, single-worker API.

A standalone browser starts a new session on a top-level navigation. Electron's
private server only admits a browser after an explicit, single-use handoff.
Both paths use the existing API application and stream SSE without buffering.
"""
from pathlib import Path
import secrets
import time

from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send


_SECURITY = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; frame-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
}
_HANDOFF = "/_browser/open/"
_WEB_FILES = {"/", "/index.html", "/startup.css", "/theme-init.js", "/favicon.ico"}


def _matches(supplied: str, expected: str) -> bool:
    return bool(expected and supplied.isascii() and secrets.compare_digest(supplied, expected))


def _denied(status: int = 403) -> JSONResponse:
    return JSONResponse({"detail": "请从 AI Group 重新打开此页面"}, status_code=status)


class WorkspaceBrowser:
    """Loopback-only gateway. The desktop API token never reaches a web page."""

    def __init__(self, api: ASGIApp, frontend: Path, *, port: int | None = None,
                 instance_id: str = "", desktop_token: str = ""):
        self.api = api
        self.frontend = frontend.resolve()
        self.static = GZipMiddleware(StaticFiles(directory=self.frontend, html=True, check_dir=False),
                                     minimum_size=2048, compresslevel=4)
        self.port = port
        self.desktop_token = desktop_token
        self.instance_id = instance_id
        self.session = secrets.token_hex(32)
        self.tickets: dict[str, float] = {}

    def _launch(self):
        if not (self.frontend / "index.html").is_file():
            return JSONResponse({"detail": "找不到应用页面"}, status_code=503)
        now = time.monotonic()
        self.tickets = {key: expiry for key, expiry in self.tickets.items() if expiry > now}
        if len(self.tickets) >= 8:
            self.tickets.pop(next(iter(self.tickets)))
        ticket = secrets.token_hex(32)
        self.tickets[ticket] = now + 60
        return JSONResponse({"ticket": ticket})

    def _exchange(self, path: str):
        ticket = path[len(_HANDOFF):]
        if self.tickets.pop(ticket, 0) <= time.monotonic():
            return PlainTextResponse("打开链接已失效，请从桌面应用重新打开。", status_code=410)
        return RedirectResponse("/", status_code=303)

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.api(scope, receive, send)

        request = Request(scope)
        headers = request.headers
        path, method = scope["path"], scope["method"]
        port = self.port or (scope.get("server") or ("", 0))[1]
        host = "127.0.0.1" if port == 80 else f"127.0.0.1:{port}"
        hosts = {"127.0.0.1", "127.0.0.1:80"} if port == 80 else {host}
        cookie = f"ag_{'desk' if self.desktop_token else 'web'}_{port}"
        origin = headers.get("origin")
        private = "x-ai-group-desktop" in headers
        new_session = False
        static = False

        async def respond(event: Message):
            if event["type"] == "http.response.start":
                response = MutableHeaders(scope=event)
                for key, value in _SECURITY.items():
                    response[key] = value
                if new_session and event["status"] in (200, 303, 304):
                    response.append("set-cookie", f"{cookie}={self.session}; Path=/; HttpOnly; SameSite=Strict")
                if static and event["status"] in (200, 304):
                    if path.endswith(".js"):
                        response["content-type"] = "text/javascript; charset=utf-8"
                    if path.endswith(".css"):
                        response["content-type"] = "text/css; charset=utf-8"
                    response["cache-control"] = (
                        "private, max-age=31536000, immutable" if path.startswith("/assets/")
                        else "no-store" if path in ("/", "/index.html") else "no-cache"
                    )
                else:
                    response["cache-control"] = "no-store"
            await send(event)

        # Validate the authority before processing credentials, redirects or
        # preflights. A page on another loopback port is a different origin.
        if len(headers.getlist("host")) != 1 or headers["host"] not in hosts:
            return await _denied()(scope, receive, respond)
        if private:
            if not _matches(headers["x-ai-group-desktop"], self.desktop_token):
                return await _denied(401)(scope, receive, respond)
            if origin not in (None, "app://ai-group"):
                return await _denied()(scope, receive, respond)
            if path == "/_browser/launch" and method == "POST":
                return await self._launch()(scope, receive, respond)
            return await self.api(scope, receive, respond)

        direct = method == "GET" and path in ("/", "/index.html")
        if (origin is not None and origin not in {"http://" + name for name in hosts}) or (
            headers.get("sec-fetch-site") not in (None, "same-origin", "none")
            and not (direct and not self.desktop_token and headers.get("sec-fetch-mode") == "navigate")
        ):
            return await _denied()(scope, receive, respond)

        if not self.desktop_token and path == "/_instance" and method == "GET":
            return await JSONResponse({"instance_id": self.instance_id})(scope, receive, respond)
        if self.desktop_token and path.startswith(_HANDOFF) and method == "GET":
            new_session = True
            return await self._exchange(path)(scope, receive, respond)

        authenticated = _matches(request.cookies.get(cookie, ""), self.session)
        if direct and not self.desktop_token:
            new_session = True
        elif not authenticated:
            return await _denied(401)(scope, receive, respond)

        if path.startswith("/api/") or path == "/health":
            return await self.api(scope, receive, respond)
        if (path in _WEB_FILES or path.startswith(("/assets/", "/brand/", "/logos/"))) and method in ("GET", "HEAD"):
            static = True
            try:
                return await self.static(scope, receive, respond)
            except HTTPException as error:
                return await PlainTextResponse("页面不存在", status_code=error.status_code)(scope, receive, respond)
        return await PlainTextResponse("页面不存在", status_code=404)(scope, receive, respond)


def create_browser_app(frontend: Path, port: int, instance_id: str) -> ASGIApp:
    from app.main import create_app

    return WorkspaceBrowser(create_app(), frontend, port=port, instance_id=instance_id)
