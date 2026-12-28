"""Exercise the real SDK against synthetic wire responses; no paid requests."""
import json
import unittest

import httpx
import openai
from autogen_core.models import CreateResult, UserMessage

from app.services.discussion.answer_stream import AnswerStream
from app.services.discussion.errors import describe_error
from app.services.discussion.model_response import EmptyModelResponse, IncompleteModelResponse, IncompleteStream, require_complete
from app.services.models.chat_compat import CompatibleChatClient


class ModelCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    async def exchange(self, finish="stop", body="可见正文", model="fixture", base="https://example.invalid/v1"):
        requests = []

        def handler(request):
            requests.append(json.loads(request.content))
            records = []
            for delta, reason in (({"reasoning_content": "PRIVATE-THOUGHT"}, None),
                                  ({"reasoning_content": "", "content": body}, finish)):
                record = {"id": "fixture", "object": "chat.completion.chunk", "created": 0, "model": model,
                          "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                if reason:
                    record["usage"] = {"prompt_tokens": 103, "completion_tokens": 8192, "total_tokens": 8295}
                records.append(record)
            wire = "".join("data: " + json.dumps(record) + "\n\n" for record in records) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=wire.encode())

        client = CompatibleChatClient(model=model, api_key="fixture", base_url=base, max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            model_info={"vision": False, "function_calling": False, "json_output": False,
                        "family": "custom", "structured_output": False})
        stream, visible, result = AnswerStream(), "", None
        try:
            args = {"max_tokens": 16384, **client.request_options("search_plan", 4096)}
            async for part in client.create_stream([UserMessage(content="synthetic", source="user")], extra_create_args=args):
                if isinstance(part, str):
                    visible += stream.feed(part)
                else:
                    result = part
        finally:
            await client.close()
        self.assertIsInstance(result, CreateResult)
        self.assertEqual(result.usage.prompt_tokens, 103)
        self.assertEqual(result.usage.completion_tokens, 8192)
        self.assertNotIn("PRIVATE-THOUGHT", visible)
        self.assertEqual(visible, body)
        self.assertEqual(requests[0]["max_tokens"], 16384)
        return result, requests[0]

    async def test_usage_and_finish_reason_in_one_packet_preserve_truncation(self):
        for reason in ("length", "max_tokens", "content_filter"):
            result, _ = await self.exchange(reason)
            with self.assertRaises(IncompleteModelResponse) as caught:
                require_complete(result)
            self.assertEqual(caught.exception.content, "可见正文")
            self.assertEqual(caught.exception.error_code, "content_filter" if reason == "content_filter" else "output_limit")

    async def test_empty_reasoning_delta_does_not_hide_real_answer(self):
        result, payload = await self.exchange("end_turn")
        require_complete(result)
        self.assertEqual(result.content, "可见正文")
        self.assertNotIn("reasoning_effort", payload)

    async def test_missing_provider_stop_marker_is_not_success(self):
        result, _ = await self.exchange("unknown")
        with self.assertRaises(IncompleteStream):
            require_complete(result)

    async def test_thought_without_answer_is_actionable_failure(self):
        result, _ = await self.exchange(body="")
        with self.assertRaises(EmptyModelResponse) as caught:
            require_complete(result)
        self.assertEqual(describe_error(caught.exception).code, "reasoning_only")
        self.assertNotIn("PRIVATE-THOUGHT", str(caught.exception))

    async def test_official_glm_forced_thinking_is_bounded_not_disabled(self):
        _, payload = await self.exchange(model="glm-5.3", base="https://open.bigmodel.cn/api/paas/v4")
        self.assertEqual(payload["reasoning_effort"], "low")
        self.assertNotIn("thinking", payload)
        _, custom = await self.exchange(model="glm-5.3")
        self.assertNotIn("reasoning_effort", custom)

    def test_upstream_errors_are_classified_without_exposing_private_fields(self):
        for status, code in ((400, "request_rejected"), (401, "authentication"), (403, "permission"),
                             (404, "model_not_found"), (429, "rate_limit"), (503, "upstream")):
            response = httpx.Response(status, request=httpx.Request("POST", "https://private.invalid/?key=SECRET"))
            error = openai.APIStatusError("SECRET user data", response=response, body={"key": "SECRET"})
            failure = describe_error(error)
            self.assertEqual(failure.code, code)
            self.assertNotIn("SECRET", failure.message)
            self.assertNotIn("private.invalid", failure.message)
