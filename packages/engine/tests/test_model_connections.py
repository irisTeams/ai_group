"""Model setup contracts; no database writes or external model requests."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app.core.database import get_db
from app.main import create_app
from app.services.models.connections import discover_models


class ModelConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.db = SimpleNamespace(flush=AsyncMock())

        async def fake_db():
            yield self.db

        self.app.dependency_overrides[get_db] = fake_db
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.body = {
            "provider_name": "OpenAI", "api_base": "https://api.openai.com/v1/",
            "api_key": "test-only-key", "name": "Model", "model_name": "model-id",
        }

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_validation_never_echoes_credentials_in_failed_requests(self):
        for path in ("models/connections", "models/configs", "embedding/configs", "rerank/configs"):
            for body in ({"api_key": "fixture-redact"}, {"name": "test", "api_key": ["fixture-redact"]}):
                response = await self.client.post(f"/api/{path}", json=body)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn("fixture-redact", response.text)

    async def test_official_preset_does_not_reuse_same_name_router(self):
        old = SimpleNamespace(id="router", name="OpenAI", api_base="https://router.example/v1")
        official = SimpleNamespace(id="official", color="#555555")
        create_provider = AsyncMock(return_value=official)
        create_model = AsyncMock(return_value=SimpleNamespace(id="model"))
        with patch.multiple("app.services.models.connections", list_providers=AsyncMock(return_value=[old]),
                            create_provider=create_provider, create_model_config=create_model):
            response = await self.client.post("/api/models/connections", json=self.body)
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("test-only-key", response.text)
        self.assertEqual(create_provider.await_args.args[1]["api_base"], "https://api.openai.com/v1")
        self.assertEqual(create_model.await_args.args[1]["provider_id"], "official")

    async def test_matching_provider_reused_and_model_identifier_preserved(self):
        existing = SimpleNamespace(id="existing", name="OpenAI", api_base="https://api.openai.com/v1", color="#555555")
        create_provider = AsyncMock()
        create_model = AsyncMock(return_value=SimpleNamespace(id="model"))
        body = {**self.body, "model_name": " vendor/custom-model:latest ", "name": " Friendly name "}
        with patch.multiple("app.services.models.connections", list_providers=AsyncMock(return_value=[existing]),
                            create_provider=create_provider, create_model_config=create_model):
            response = await self.client.post("/api/models/connections", json=body)
        self.assertEqual(response.status_code, 201)
        create_provider.assert_not_awaited()
        self.assertEqual(create_model.await_args.args[1]["model_name"], "vendor/custom-model:latest")
        self.assertEqual(create_model.await_args.args[1]["name"], "Friendly name")

    async def test_invalid_connections_fail_before_provider_creation(self):
        bad_values = [
            {"api_key": " "}, {"name": " "}, {"model_name": " "}, {"provider_name": " "},
            {"api_base": "file:///etc/passwd"}, {"api_base": "https://user:secret@example.com/v1"},
            {"api_base": "https://example.com/v1?key=secret"},
            {"api_base": "https://example.com/v1/chat/completions"},
        ]
        with patch("app.services.models.connections.create_provider", AsyncMock()) as create_provider:
            for values in bad_values:
                response = await self.client.post("/api/models/connections", json={**self.body, **values})
                self.assertIn(response.status_code, (400, 422), values)
            create_provider.assert_not_awaited()

    async def test_ollama_can_be_saved_without_key(self):
        create_model = AsyncMock(return_value=SimpleNamespace(id="model"))
        with patch.multiple("app.services.models.connections", list_providers=AsyncMock(return_value=[]),
                            create_provider=AsyncMock(return_value=SimpleNamespace(id="local", color="#555555")),
                            create_model_config=create_model):
            response = await self.client.post("/api/models/connections", json={
                **self.body, "provider_name": "Ollama", "api_base": "http://localhost:11434/v1", "api_key": "",
            })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(create_model.await_args.args[1]["api_key"], "")

    async def test_saved_provider_identity_is_authoritative(self):
        with patch("app.services.models.connections.get_provider", AsyncMock(return_value=SimpleNamespace(name="Remote"))):
            response = await self.client.post("/api/models/connections", json={
                **self.body, "provider_id": "saved", "provider_name": "Ollama", "api_key": "",
            })
        self.assertEqual(response.status_code, 400)

    async def test_catalog_forwards_credentials_only_in_header_and_filters_metadata(self):
        requests = []

        def upstream(request):
            requests.append(request)
            return httpx.Response(200, json={"data": [
                {"id": "z", "name": "Z model", "context_length": 32768},
                {"id": "a"}, {"id": "z", "name": "Z model", "context_length": 32768},
                {"id": "image", "architecture": {"output_modalities": ["image"]}},
                None, {"id": 1}, {"id": ""},
            ]})

        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        with patch("app.services.models.connections.httpx.AsyncClient", return_value=mock_client):
            items = await discover_models("https://provider.example/v1/", "test-only-key")
        self.assertEqual([item["id"] for item in items], ["a", "z"])
        self.assertEqual(items[1]["context_window"], 32768)
        self.assertEqual(str(requests[0].url), "https://provider.example/v1/models")
        self.assertEqual(requests[0].headers["authorization"], "Bearer test-only-key")

    async def test_catalog_errors_never_echo_upstream_body_or_follow_redirects(self):
        for status in (302, 401, 403, 404, 429, 500):
            requests = []

            def upstream(request):
                requests.append(request)
                return httpx.Response(status, text="secret-upstream-key", headers={"Location": "https://other.example"})

            mock_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
            with patch("app.services.models.connections.httpx.AsyncClient", return_value=mock_client):
                with self.assertRaises(HTTPException) as error:
                    await discover_models("https://provider.example/v1", "test-only-key")
            self.assertNotIn("secret-upstream-key", error.exception.detail)
            self.assertEqual(len(requests), 1)

    async def test_image_capability_uses_metadata_and_never_guesses_from_name(self):
        def upstream(request):
            return httpx.Response(200, json={"data": [
                {"id": "deepseek-flash", "input_modalities": ["text", "image"], "output_modalities": ["text"], "context_window": 1048576},
                {"id": "deepseek-v4-pro", "input_modalities": ["text"]},
                {"id": "unknown-vision-model"},
                {"id": "router/model", "architecture": {"input_modalities": ["image", "text"], "output_modalities": ["text"]}},
                {"id": "mistral-model", "capabilities": {"vision": True}},
                {"id": "generator", "output_modalities": ["image"]},
            ]})
        client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        with patch("app.services.models.connections.httpx.AsyncClient", return_value=client):
            items = {item["id"]: item for item in await discover_models("https://example.test/v1", "test")}
        self.assertTrue(items["deepseek-flash"]["accepts_image"])
        self.assertFalse(items["deepseek-v4-pro"]["accepts_image"])
        self.assertIsNone(items["unknown-vision-model"]["accepts_image"])
        self.assertTrue(items["router/model"]["accepts_image"])
        self.assertTrue(items["mistral-model"]["accepts_image"])
        self.assertEqual(items["deepseek-flash"]["context_window"], 1048576)
        self.assertNotIn("generator", items)

    async def test_connection_saves_explicit_image_capability(self):
        create_model = AsyncMock(return_value=SimpleNamespace(id="model"))
        with patch.multiple("app.services.models.connections", list_providers=AsyncMock(return_value=[]),
                            create_provider=AsyncMock(return_value=SimpleNamespace(id="provider", color="#555555")),
                            create_model_config=create_model):
            response = await self.client.post("/api/models/connections", json={**self.body, "accepts_image": True})
        self.assertEqual(response.status_code, 201)
        self.assertTrue(create_model.await_args.args[1]["accepts_image"])

    async def test_anthropic_catalog_auth_is_scoped_to_official_host(self):
        for host in ("api.anthropic.com", "router.example", "api.anthropic.com.example"):
            requests = []

            def upstream(request):
                requests.append(request)
                return httpx.Response(200, json={"data": [{"id": "claude-test", "display_name": "Claude test"}]})

            mock_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
            with patch("app.services.models.connections.httpx.AsyncClient", return_value=mock_client):
                items = await discover_models(f"https://{host}/v1", "test-only-key")
            self.assertEqual(items[0]["name"], "Claude test")
            if host == "api.anthropic.com":
                self.assertEqual(requests[0].headers["x-api-key"], "test-only-key")
                self.assertEqual(requests[0].headers["anthropic-version"], "2023-06-01")
                self.assertEqual(requests[0].url.params["limit"], "1000")
                self.assertNotIn("authorization", requests[0].headers)
            else:
                self.assertEqual(requests[0].headers["authorization"], "Bearer test-only-key")
                self.assertNotIn("x-api-key", requests[0].headers)

    async def test_catalog_timeout_malformed_and_oversize_responses_have_actionable_errors(self):
        for kind in ("timeout", "html", "shape", "oversize"):
            def upstream(request):
                if kind == "timeout":
                    raise httpx.ReadTimeout("secret-upstream-key", request=request)
                if kind == "html":
                    return httpx.Response(200, text="<html>secret-upstream-key</html>")
                if kind == "shape":
                    return httpx.Response(200, json={"items": []})
                return httpx.Response(200, content=b"x" * (4 * 1024 * 1024 + 1))

            mock_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
            with patch("app.services.models.connections.httpx.AsyncClient", return_value=mock_client):
                with self.assertRaises(HTTPException) as error:
                    await discover_models("https://provider.example/v1", "test-only-key")
            self.assertIn("模型 ID", error.exception.detail)
            self.assertNotIn("secret-upstream-key", error.exception.detail)
