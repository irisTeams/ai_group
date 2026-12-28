"""Small compatibility boundary for the pinned AutoGen OpenAI adapter."""
from urllib.parse import urlsplit
import asyncio
from openai import NOT_GIVEN, DefaultAsyncHttpxClient
from app.core.http_client import client_options

from autogen_ext.models.openai import OpenAIChatCompletionClient


class CompatibleChatClient(OpenAIChatCompletionClient):
    def __init__(self, **kwargs):
        if kwargs.get("http_client") is None:
            kwargs["http_client"] = DefaultAsyncHttpxClient(**client_options())
        super().__init__(**kwargs)

    # Some compatible APIs put finish_reason and usage in the same packet.
    # AutoGen 0.7 drops the stop reason in that case; separate the two without
    # changing text, token accounting or termination semantics.
    async def _create_stream_chunks(self, tool_params, oai_messages, create_args, cancellation_token):
        # Own the SDK stream explicitly. The pinned adapter does not close it
        # when iteration is cancelled while waiting for a silent provider.
        # AutoGen 0.7 retains every linked future (including its SDK packet)
        # for the lifetime of a token. Only the current read needs cancelling.
        pending = None

        def cancel_read():
            current = pending
            if current is not None and not current.done():
                current.get_loop().call_soon_threadsafe(current.cancel)

        if cancellation_token is not None:
            cancellation_token.add_callback(cancel_read)

        async def read(awaitable):
            nonlocal pending
            if cancellation_token is None:
                return await awaitable
            pending = asyncio.ensure_future(awaitable)
            try:
                if cancellation_token.is_cancelled():
                    pending.cancel()
                return await pending
            finally:
                pending = None

        stream = await read(self._client.chat.completions.create(
            messages=oai_messages, stream=True,
            tools=tool_params if tool_params else NOT_GIVEN, **create_args))
        try:
            while True:
                try:
                    original = await read(anext(stream))
                except StopAsyncIteration:
                    break
                chunk = original
                for index, choice in enumerate(original.choices):
                    empty_thought = choice.delta.content and (choice.delta.model_extra or {}).get("reasoning_content") == ""
                    if empty_thought or choice.finish_reason in ("max_tokens", "end_turn"):
                        if chunk is original:
                            chunk = original.model_copy(deep=True)
                        corrected = chunk.choices[index]
                        if empty_thought:
                            corrected.delta.model_extra["reasoning_content"] = None
                        if choice.finish_reason == "max_tokens":
                            corrected.finish_reason = "length"
                        elif choice.finish_reason == "end_turn":
                            corrected.finish_reason = "stop"
                if chunk.choices and chunk.usage is not None:
                    yield chunk.model_copy(update={"usage": None})
                    yield chunk.model_copy(update={"choices": []})
                else:
                    yield chunk
        finally:
            await stream.close()

    def request_options(self, phase, output_limit):
        model = self._create_args.get("model", "").lower()
        host = urlsplit(str(self._client.base_url)).hostname
        # GLM-5.3 is forced-thinking: never send thinking=disabled. Bound its
        # effort for short requests instead. Other/custom gateways stay generic.
        if host in {"open.bigmodel.cn", "api.z.ai"} and model in {"glm-5.3", "glm-5.3-flash"}:
            return {"reasoning_effort": "low" if phase == "search_plan" or output_limit <= 8192 else "high"}
        return {}
