"""Chat API contracts and legacy media rejection; no database or paid model calls."""
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app.core.database import get_db
from app.main import create_app
from app.services.discussion.chat_runtime import ChatRuntime
from app.services.discussion.model_client import create_model_client
from app.services.discussion.stream_hub import StreamHub, stream_events


class TextChatContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.db = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), get=AsyncMock(return_value=None))

        async def fake_db():
            yield self.db

        self.app.dependency_overrides[get_db] = fake_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        ChatRuntime.finish("test-session")
        StreamHub.remove_session("test-session")

    async def test_chat_rejects_image_payload_before_saving(self):
        response = await self.client.post("/api/chat/send", json={
            "session_id": "test-session", "model_id": "text-model",
            "message": "hello", "images": ["https://example.invalid/image.png"],
        })
        self.assertEqual(response.status_code, 422)
        self.db.flush.assert_not_awaited()

    async def test_create_and_update_reject_media_generation_modes(self):
        for modality in ("video", "image"):
            response = await self.client.post("/api/models/configs", json={
                "name": "test", "provider_id": "provider", "modality": modality,
            })
            self.assertEqual(response.status_code, 422)
            response = await self.client.put("/api/models/configs/old", json={"modality": modality})
            self.assertEqual(response.status_code, 422)

    async def test_chat_model_image_input_can_be_enabled_and_disabled(self):
        model = SimpleNamespace(id="vision-model", provider=SimpleNamespace(name="Ollama", api_base=""),
                                provider_id="local", api_base="", api_key="", model_name="vision")
        update = AsyncMock(return_value=model)
        with patch.multiple("app.routers.model_configs",
                            get_model_config=AsyncMock(return_value=model), update_model_config=update):
            for enabled in (True, False):
                response = await self.client.put("/api/models/configs/vision-model", json={"accepts_image": enabled})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["id"], model.id)
                self.assertEqual(update.await_args.args[2], {"accepts_image": enabled})

    async def test_image_upload_route_is_removed(self):
        response = await self.client.post("/api/upload/image", files={"file": ("test.png", b"test")})
        self.assertEqual(response.status_code, 404)

    async def test_text_send_persists_text_and_schedules_text_worker(self):
        session = SimpleNamespace(is_discussing=False)
        model = SimpleNamespace(id="text-model", name="Test", model_name="test", api_base="",
                                modality="text", context_window=32768, is_chief_judge=False,
                                enabled=True, provider=SimpleNamespace(id="provider", name="test", api_base="https://mock.invalid/v1"),
                                api_key="test")
        message = SimpleNamespace(
            id="msg", session_id="test-session", type="user", model_id=None,
            content="hello", phase="chat", reply_to=None, round=1, created_at=datetime.now(),
        )
        worker = AsyncMock()
        create_message = AsyncMock(return_value=message)
        with patch.multiple(
            "app.routers.single_chat",
            get_session=AsyncMock(return_value=session), get_model_config=AsyncMock(return_value=model),
            next_round_number=AsyncMock(return_value=1), count_messages=AsyncMock(return_value=1),
            create_run=AsyncMock(return_value=SimpleNamespace(id="run", round=1)),
            prepare_start=AsyncMock(return_value=(session, None, None)),
            create_message=create_message, _run_single_chat_background=worker,
            queue_title=AsyncMock(),
        ):
            response = await self.client.post("/api/chat/send", json={
                "session_id": "test-session", "model_id": "text-model", "message": " hello ",
            })
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["user_msg"]["content"], "hello")
        self.assertNotIn("images", create_message.await_args.args[1])
        worker.assert_awaited_once()
        self.assertTrue(session.is_discussing)

    async def test_busy_session_rejects_second_request(self):
        with patch("app.routers.single_chat.prepare_start", AsyncMock(side_effect=HTTPException(409, "当前会话正在生成"))):
            response = await self.client.post("/api/chat/send", json={
                "session_id": "test-session", "model_id": "model", "message": "hello",
            })
        self.assertEqual(response.status_code, 409)

    def test_legacy_media_models_cannot_construct_chat_clients(self):
        for modality in ("video", "image"):
            with self.assertRaises(ValueError):
                create_model_client(SimpleNamespace(modality=modality))

    def test_stop_cancels_active_text_token(self):
        token = ChatRuntime.start("test-session")
        self.assertTrue(ChatRuntime.cancel("test-session"))
        self.assertTrue(token.is_cancelled())
        ChatRuntime.finish("test-session")
        self.assertFalse(ChatRuntime.cancel("test-session"))

    async def test_model_error_does_not_end_other_models_stream(self):
        StreamHub.reset_session("test-session")
        await StreamHub.put("test-session", {"type": "error", "msg_id": "failed-model", "error": "unavailable"})
        await StreamHub.put("test-session", {"type": "complete", "msg_id": "working-model", "content": "answer"})
        StreamHub.close_session("test-session")
        events = [event async for event in stream_events("test-session")]
        self.assertEqual([event["type"] for event in events], ["error", "complete", "done"])

    async def test_stop_waits_for_worker_to_persist_before_releasing_session(self):
        session = SimpleNamespace(is_discussing=True, phase="chat")
        token = ChatRuntime.start("test-session")
        run = SimpleNamespace(id=None, status="running", mode="single")
        self.db.scalar = AsyncMock(return_value=run)
        with patch("app.routers.discussion_cancel.lock_session", AsyncMock(return_value=session)):
            response = await self.client.post("/api/discussion/cancel/test-session")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(token.is_cancelled())
        self.assertTrue(session.is_discussing)
        self.db.flush.assert_not_awaited()
        self.assertEqual(run.status, "cancelling")


if __name__ == "__main__":
    unittest.main()
