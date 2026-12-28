import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

from app.core.database import get_db
from app.main import create_app


class ReadinessTests(unittest.IsolatedAsyncioTestCase):
    async def test_database_failure_returns_503_without_connection_details(self):
        app = create_app()
        async def database():
            yield SimpleNamespace(scalar=AsyncMock(side_effect=RuntimeError("private connection detail")))
        app.dependency_overrides[get_db] = database
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            response = await client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)

    async def test_ready_health_and_cors_keep_local_scope(self):
        app = create_app()
        async def database():
            yield SimpleNamespace(scalar=AsyncMock(return_value=1))
        app.dependency_overrides[get_db] = database
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            response = await client.get("/health")
            self.assertEqual(response.json()["database"], "ready")
            self.assertEqual(response.json()["schema"], "022")
            for origin, expected in (("http://127.0.0.1:5173", 200), ("http://192.0.2.20:5173", 400)):
                preflight = await client.options("/api/chat/send", headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
                self.assertEqual(preflight.status_code, expected)


if __name__ == "__main__":
    unittest.main()
