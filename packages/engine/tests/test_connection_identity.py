"""Exercise saved connections and SDK arguments without contacting a model server."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.main import create_app
from app.models.orm import ModelConfig, ModelProvider
from app.repositories.models import get_model_config
from app.services.discussion.model_client import create_model_client
from app.services.discussion.runtime_config import ModelSnapshot
from app.services.models.connections import model_runnable


class ConnectionIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.engine = create_async_engine("sqlite+aiosqlite:///" + Path(folder, "models.db").as_posix())
        self.addAsyncCleanup(self.engine.dispose)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as db:
            await db.run_sync(Base.metadata.create_all)
        async with self.factory.begin() as db:
            db.add_all([
                ModelProvider(id="a", name="A", api_base="https://a.invalid/v1/"),
                ModelProvider(id="b", name="B", api_base="https://b.invalid/v1/"),
                ModelProvider(id="local", name="Ollama"),
                ModelProvider(id="empty", name="Anthropic proxy"),
                ModelProvider(id="official", name="OpenAI"),
            ])
            db.add(ModelConfig(
                id="selected", name="Selected", model_name="vendor/custom:v2", provider_id="a",
                api_base="https://override.invalid/v1/", api_key="fixture-a",
                context_window=65536, accepts_image=True,
            ))

        async def isolated_db():
            async with self.factory.begin() as db:
                yield db

        app = create_app()
        app.dependency_overrides[get_db] = isolated_db
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/models/",
        ))

    async def saved(self, model_id="selected"):
        async with self.factory() as db:
            return await get_model_config(db, model_id)

    async def change(self, status=200, **fields):
        response = await self.client.put("configs/selected", json=fields)
        self.assertEqual(response.status_code, status, response.text)
        self.assertNotIn("fixture-", response.text)

    def assert_client(self, model, address, key, model_id="vendor/custom:v2"):
        self.assertTrue(model_runnable(model))
        with patch("app.services.discussion.model_client.CompatibleChatClient") as sdk:
            create_model_client(model)
        sdk.assert_called_once()
        args = sdk.call_args.kwargs
        self.assertEqual((args["base_url"], args["api_key"], args["model"]), (address, key, model_id))

    async def test_provider_switch_drops_old_override_and_keeps_inflight_snapshot_intact(self):
        before = ModelSnapshot.capture(await self.saved())
        await self.change(400, provider_id="b")
        self.assert_client(await self.saved(), "https://override.invalid/v1", "fixture-a")
        await self.change(provider_id="b", api_key=" fixture-b ")
        current = await self.saved()
        self.assertEqual((current.provider_id, current.api_base), ("b", ""))
        self.assertFalse(current.accepts_image)
        self.assert_client(ModelSnapshot.capture(current), "https://b.invalid/v1", "fixture-b")
        self.assert_client(before, "https://override.invalid/v1", "fixture-a")
        self.assertNotIn("fixture-", str(before.audit()))
        self.assertNotIn("fixture-", (await self.client.get("configs")).text)

    async def test_only_a_real_address_change_requires_a_new_key(self):
        await self.change(api_base=" https://override.invalid/v1/// ", api_key="")
        current = await self.saved()
        self.assertEqual((current.accepts_image, current.context_window), (True, 65536))
        self.assert_client(current, "https://override.invalid/v1", "fixture-a")
        await self.change(400, api_base="https://other.invalid/v1")
        await self.change(400, api_base="", api_key=" ")
        self.assert_client(await self.saved(), "https://override.invalid/v1", "fixture-a")
        await self.change(api_base="", api_key="fixture-default", context_window=16384)
        await self.change(api_base="https://a.invalid/v1", name="Renamed")
        self.assert_client(await self.saved(), "https://a.invalid/v1", "fixture-default")
        self.assertEqual((await self.saved()).context_window, 16384)
        await self.change(api_base="https://other.invalid/v1", api_key="fixture-new", model_name=" custom:latest ")
        self.assert_client(await self.saved(), "https://other.invalid/v1", "fixture-new", "custom:latest")

    async def test_ollama_never_keeps_a_remote_secret(self):
        await self.change(provider_id="local")
        await self.change(api_key="fixture-unwanted")
        current = await self.saved()
        self.assertEqual((current.api_base, current.api_key), ("", ""))
        self.assert_client(current, "http://localhost:11434/v1", "ollama")
        await self.change(400, provider_id="a")
        base = {"provider_id": "local", "api_key": "fixture-unwanted"}
        direct = await self.client.post("configs", json={**base, "name": "Direct", "model_name": "direct"})
        self.assertEqual(direct.status_code, 201)
        body = {**base, "provider_name": "Ignored", "api_base": "http://localhost:11434/v1/"}
        single = await self.client.post("connections", json={**body, "name": "One", "model_name": "one"})
        self.assertEqual(single.status_code, 201)
        batch = await self.client.post("connections/batch", json={**body, "models": [
            {"name": "Duplicate", "model_name": "vendor/custom:v2"}, {"name": "Two", "model_name": "two"},
        ]})
        self.assertEqual(batch.status_code, 201)
        self.assertEqual(batch.json()["skipped_ids"], ["selected"])
        self.assertEqual(len(batch.json()["ids"]), 1)
        for model_id in [direct.json()["id"], single.json()["id"], *batch.json()["ids"]]:
            self.assertEqual((await self.saved(model_id)).api_key, "")

    async def test_unusable_legacy_models_cannot_run_or_be_enabled_as_defaults(self):
        await self.change(422, model_name=" ")
        await self.change(400, provider_id="empty", api_key="fixture-empty")
        for values in (
            {"model_name": "  "}, {"provider_id": "empty", "api_base": ""},
            {"api_base": "https://name:pass@bad.invalid/v1"}, {"api_key": " "},
        ):
            async with self.factory.begin() as db:
                row = await db.get(ModelConfig, "selected")
                for field, value in ({"provider_id": "a", "api_base": "", "model_name": "test",
                                      "api_key": "fixture-a", "enabled": True} | values).items():
                    setattr(row, field, value)
            bad = await self.saved()
            self.assertFalse(model_runnable(bad))
            with patch("app.services.discussion.model_client.CompatibleChatClient") as sdk:
                with self.assertRaises(ValueError):
                    create_model_client(ModelSnapshot.capture(bad))
                sdk.assert_not_called()
            chief = await self.client.post("chief-judge", json={"model_id": "selected"})
            self.assertEqual(chief.status_code, 400)
            self.assertEqual((await self.client.post("configs/selected/toggle")).status_code, 200)
            self.assertEqual((await self.client.post("configs/selected/toggle")).status_code, 400)

    async def test_known_default_and_explicit_custom_address_are_distinct(self):
        await self.change(provider_id="official", api_key="fixture-official")
        self.assert_client(await self.saved(), "https://api.openai.com/v1", "fixture-official")
        await self.change(provider_id="empty", api_base="https://proxy.invalid/v1/", api_key="fixture-proxy")
        self.assert_client(await self.saved(), "https://proxy.invalid/v1", "fixture-proxy")
        for url in ("https://user:pass@a.invalid", "https://a.invalid?key=fixture-key", "file:///tmp/test"):
            response = await self.client.post("providers", json={"name": "Test", "api_base": url})
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("fixture-key", response.text)

    async def test_disable_drops_the_chief_role_and_explicit_reset_restores_window(self):
        response = await self.client.post("chief-judge", json={"model_id": "selected"})
        self.assertEqual(response.status_code, 200)
        await self.change(enabled=False)
        disabled = await self.saved()
        self.assertFalse(disabled.enabled)
        self.assertFalse(disabled.is_chief_judge)
        self.assertEqual(disabled.context_window, 65536)
        await self.change(provider_id="local", enabled=True, context_window=32768, accepts_image=True)
        self.assertTrue((await self.saved()).accepts_image)
        await self.change(context_window=None)
        self.assertEqual((await self.saved()).context_window, 8192)

    async def test_concurrent_updates_each_lock_and_read_the_connection_once(self):
        locks = []

        @event.listens_for(self.engine.sync_engine, "before_execute")
        def record_model_reads(connection, clause, *_):
            if clause.is_select and clause.column_descriptions[0].get("entity") is ModelConfig:
                locked = clause._for_update_arg is not None
                locks.append(locked)
                if locked and not connection.connection.driver_connection.in_transaction:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")

        await asyncio.gather(
            self.change(provider_id="b", api_key="fixture-b"),
            self.change(api_base="https://extra.invalid/v1", api_key="fixture-extra"),
        )
        self.assertEqual(locks, [True, True])
        current = await self.saved()
        self.assertEqual(current.provider_id, "b")
        if current.api_base:
            self.assert_client(current, "https://extra.invalid/v1", "fixture-extra")
        else:
            self.assert_client(current, "https://b.invalid/v1", "fixture-b")
