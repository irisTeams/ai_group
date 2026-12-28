"""Contracts shared by the portable Web server and the desktop browser handoff."""
import asyncio
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import httpx
from starlette.responses import JSONResponse, StreamingResponse

from app.core.browser_app import WorkspaceBrowser


async def echo_api(scope, receive, send):
    if scope["path"] == "/api/events":
        async def messages():
            yield b"data: first\n\n"
            await asyncio.sleep(0)
            yield b"data: last\n\n"
        return await StreamingResponse(messages(), media_type="text/event-stream")(scope, receive, send)
    return await JSONResponse({"method": scope["method"], "path": scope["path"]})(scope, receive, send)


class BrowserGatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.frontend = Path(root.name)
        (self.frontend / "index.html").write_text("<title>AI Group</title>", encoding="utf-8")
        (self.frontend / "assets").mkdir()
        (self.frontend / "assets" / "a-abc.js").write_text("export default 42", encoding="utf-8")
        self.token = secrets.token_hex(32)
        self.private = {"x-ai-group-desktop": self.token}
        self.base = "http://127.0.0.1:8765"

    def client(self, desktop=False, port=8765):
        app = WorkspaceBrowser(echo_api, self.frontend, desktop_token=self.token if desktop else "",
                               port=None if desktop else port, instance_id="public-instance")
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://127.0.0.1:{port}")

    async def test_browser_session_grants_only_workspace_routes(self):
        async with self.client() as web:
            self.assertEqual((await web.get("/_instance")).json(), {"instance_id": "public-instance"})
            self.assertEqual((await web.get("/api/sessions/")).status_code, 401)
            start = await web.get("/")
            self.assertEqual(start.status_code, 200)
            self.assertIn("HttpOnly", start.headers["set-cookie"])
            self.assertIn("SameSite=Strict", start.headers["set-cookie"])
            self.assertEqual(start.headers["cache-control"], "no-store")
            self.assertIn("frame-ancestors 'none'", start.headers["content-security-policy"])
            self.assertNotIn(self.token, start.text)
            asset = await web.get("/assets/a-abc.js")
            self.assertEqual(asset.status_code, 200)
            self.assertIn("javascript", asset.headers["content-type"])
            self.assertIn("immutable", asset.headers["cache-control"])
            self.assertEqual((await web.get("/assets/missing.js")).status_code, 404)
            for path in ("/docs", "/openapi.json", "/_browser/launch", "/workspace.db", "/.env"):
                self.assertEqual((await web.get(path)).status_code, 404)
            response = await web.post("/api/sessions/", headers={"Origin": self.base})
            self.assertEqual(response.json()["method"], "POST")
            self.assertEqual(response.headers["cache-control"], "no-store")
            stream = await web.get("/api/events")
            self.assertEqual(stream.content, b"data: first\n\ndata: last\n\n")
            self.assertNotIn("content-encoding", stream.headers)

    async def test_electron_token_and_browser_ticket_are_not_interchangeable(self):
        async with self.client(desktop=True) as web:
            self.assertEqual((await web.get("/")).status_code, 401)
            self.assertEqual((await web.get("/_instance")).status_code, 401)
            self.assertEqual((await web.post("/_browser/launch")).status_code, 401)
            self.assertEqual((await web.get("/health", headers=self.private)).status_code, 200)
            launch = await web.post("/_browser/launch", headers=self.private)
            self.assertEqual(launch.status_code, 200)
            ticket = launch.json()["ticket"]
            self.assertNotIn(self.token, launch.text)
            self.assertEqual((await web.get("/health", headers={"x-ai-group-desktop": ticket})).status_code, 401)
            link = "/_browser/open/" + ticket
            first, other = await asyncio.gather(web.get(link), web.get(link))
            self.assertCountEqual([first.status_code, other.status_code], [303, 410])
            redirect = first if first.status_code == 303 else other
            self.assertEqual(redirect.headers["location"], "/")
            self.assertEqual(redirect.headers["referrer-policy"], "no-referrer")
            self.assertNotIn(self.token, redirect.headers["set-cookie"])
            self.assertNotIn(ticket, redirect.headers["set-cookie"])
            self.assertEqual((await web.get("/")).status_code, 200)
            self.assertEqual((await web.get("/api/sessions/")).status_code, 200)
            self.assertEqual((await web.post("/_browser/launch")).status_code, 404)
            async with self.client(desktop=True) as restarted:
                restarted.cookies.update(web.cookies)
                self.assertEqual((await restarted.get("/api/sessions/")).status_code, 401)
                self.assertEqual((await restarted.get(link)).status_code, 410)

    async def test_expired_link_never_grants_access(self):
        async with self.client(desktop=True) as web:
            with patch("app.core.browser_app.time") as clock:
                clock.monotonic.return_value = 10
                ticket = (await web.post("/_browser/launch", headers=self.private)).json()["ticket"]
                clock.monotonic.return_value = 71
                self.assertEqual((await web.get("/_browser/open/" + ticket)).status_code, 410)
                self.assertEqual((await web.get("/health")).status_code, 401)

    async def test_local_authority_and_origin_are_exact(self):
        async with self.client() as web:
            await web.get("/")
            for headers in ({"Host": "localhost:8765"}, {"Host": "127.0.0.1:7654"}, {"Origin": "null"},
                            {"Origin": "http://127.0.0.1:4000"}, {"Sec-Fetch-Site": "cross-site"},
                            {"Origin": "https://example.org"}, {"Sec-Fetch-Site": "same-site"}):
                response = await web.post("/api/sessions/", headers=headers)
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("access-control-allow-origin", response.headers)
            self.assertEqual((await web.get("/health", headers=self.private)).status_code, 401)
        async with self.client(desktop=True) as desktop:
            response = await desktop.post("/_browser/launch", headers={**self.private, "Origin": self.base})
            self.assertEqual(response.status_code, 403)
            self.assertNotIn("ticket", response.text)

    async def test_default_http_port_normalization(self):
        async with self.client(port=80) as web:
            self.assertEqual((await web.get("/")).status_code, 200)
            self.assertEqual((await web.post("/api/sessions/", headers={"Origin": "http://127.0.0.1"})).status_code, 200)
            self.assertEqual((await web.get("/health", headers={"Host": "127.0.0.1:80"})).status_code, 200)
