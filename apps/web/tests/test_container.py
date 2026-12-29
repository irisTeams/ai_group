"""Set RUN_DOCKER_TESTS=1 to exercise a disposable Compose project."""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import unittest

import httpx

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from apps.web import container


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class TestContainer(unittest.TestCase):
    def test_published_port(self):
        for port in ("80", "8765", "65535"):
            self.assertEqual(container.published_port(port), int(port))
        for value in ("", "0", "-1", "65536", "1.5", "127.0.0.1:8000"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                container.published_port(value)

    @unittest.skipUnless(os.getenv("RUN_DOCKER_TESTS") == "1", "requires Docker Compose")
    def test_workspace_survives_container_replacement(self):
        project = "ai-group-test-" + secrets.token_hex(8)
        port = free_port()

        def compose(*args: str) -> str:
            return subprocess.check_output(
                ["docker", "compose", "-f", "compose.yaml", "-p", project, *args],
                cwd=ROOT, env={**os.environ, "AI_GROUP_PORT": str(port)}, text=True,
            ).strip()

        self.addCleanup(compose, "down", "--volumes", "--rmi", "local")
        compose("up", "--build", "--wait", "--wait-timeout", "90")
        self.assertEqual(compose("port", "web", "8765"), f"127.0.0.1:{port}")
        origin = f"http://127.0.0.1:{port}"
        with httpx.Client(base_url=origin, trust_env=False) as client:
            self.assertEqual(client.get("/health").status_code, 401)
            self.assertEqual(client.get("/", headers={"Host": "example.org"}).status_code, 403)
            page = client.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertIn("HttpOnly", page.headers["set-cookie"])
            self.assertEqual(client.get("/health").json()["database"], "ready")
            self.assertEqual(client.get("/health", headers={"Origin": "https://example.org"}).status_code, 403)
            session = client.post("/api/sessions/", json={"title": "容器重建测试"}).raise_for_status().json()

            compose("up", "--force-recreate", "--wait", "--wait-timeout", "90")
            self.assertEqual(client.get("/health").status_code, 401)
            client.get("/").raise_for_status()
            restored = client.get("/api/sessions/" + session["id"]).raise_for_status().json()
            self.assertEqual(restored["title"], session["title"])


if __name__ == "__main__":
    unittest.main()
