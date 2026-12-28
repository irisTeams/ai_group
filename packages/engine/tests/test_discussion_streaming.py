"""Exercise stream cancellation, throttling and the pinned SDK using only in-memory data."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from autogen_agentchat.messages import ModelClientStreamingChunkEvent
from autogen_core import CancellationToken
from autogen_core.models import UserMessage

from app.services.discussion.answer_stream import AnswerStream
from app.services.discussion.model_response import IncompleteStream
from app.services.discussion.stream_hub import StreamHub
from app.services.models.chat_compat import CompatibleChatClient


class AnswerPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_due_previews_materialized_without_losing_interrupted_tail(self):
        for cancel in (True, False):
            token, output = CancellationToken(), AnswerStream()
            key = "preview-test"
            closed = asyncio.Event()

            async def generate(messages, cancellation_token):
                try:
                    for part in ["<thi", "nk>private</thi", "nk>", "首段"] + ["😀汉"] * 1024:
                        yield ModelClientStreamingChunkEvent(source="fixture", content=part)
                    if cancel:
                        cancellation_token.cancel()
                        yield ModelClientStreamingChunkEvent(source="fixture", content="late")
                finally:
                    closed.set()

            StreamHub.reset_session(key)
            try:
                with patch("app.services.discussion.stream_hub.time", SimpleNamespace(monotonic=lambda: 0.0)), \
                     patch.object(StreamHub, "put", wraps=StreamHub.put) as put:
                    with self.assertRaises(asyncio.CancelledError if cancel else IncompleteStream):
                        await output.collect(SimpleNamespace(on_messages_stream=generate), [], token, key, "msg", None)
                self.assertTrue(closed.is_set())
                self.assertEqual(output.content, "首段" + "😀汉" * 1024)
                put.assert_awaited_once_with(key, {"type": "chunk", "msg_id": "msg", "content": "首段"}, run_id=None)
            finally:
                StreamHub.remove_session(key)


def packet(text: str, finish=None) -> bytes:
    body = {"id": "fixture", "object": "chat.completion.chunk", "created": 0, "model": "fixture",
            "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": finish}]}
    return ("data: " + json.dumps(body, ensure_ascii=False) + "\n\n").encode()


class ProviderStreamTests(unittest.IsolatedAsyncioTestCase):
    async def consume(self, handler, token):
        client = CompatibleChatClient(model="fixture", api_key="fixture", max_retries=0,
            base_url="https://example.invalid/v1", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            model_info={"vision": False, "function_calling": False, "json_output": False,
                        "family": "custom", "structured_output": False})
        try:
            return [item async for item in client.create_stream(
                [UserMessage(content="synthetic", source="user")], cancellation_token=token)]
        finally:
            await client.close()

    async def test_one_cancellation_handler_per_stream_despite_many_packets(self):
        def handler(request):
            wire = packet("文🙂") * 256 + packet("终", "stop") + b"data: [DONE]\n\n"
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=wire)

        token = CancellationToken()
        with patch.object(token, "add_callback", wraps=token.add_callback) as add, \
             patch.object(token, "link_future", wraps=token.link_future) as link:
            parts = await self.consume(handler, token)
        self.assertEqual(add.call_count + link.call_count, 1)
        self.assertEqual("".join(parts[:-1]), "文🙂" * 256 + "终")
        self.assertEqual(parts[-1].content, "文🙂" * 256 + "终")
        token.cancel()

    async def test_stop_while_waiting_for_headers_and_between_packets_releases_resources(self):
        for before_headers in (True, False):
            token, pending, closed = CancellationToken(), asyncio.Event(), asyncio.Event()

            class Body(httpx.AsyncByteStream):
                async def __aiter__(self):
                    yield packet("已输出")
                    pending.set()
                    await asyncio.Event().wait()

                async def aclose(self):
                    closed.set()

            async def handler(request):
                if before_headers:
                    try:
                        pending.set()
                        await asyncio.Event().wait()
                    finally:
                        closed.set()
                return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=Body())

            task = asyncio.create_task(self.consume(handler, token))
            await asyncio.wait_for(pending.wait(), timeout=5)
            token.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)
            self.assertTrue(closed.is_set())

    async def test_already_cancelled_token_starts_no_request(self):
        token = CancellationToken()
        token.cancel()
        requests = []
        with self.assertRaises(asyncio.CancelledError):
            await self.consume(requests.append, token)
        self.assertEqual(requests, [])
