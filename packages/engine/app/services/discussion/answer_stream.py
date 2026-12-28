"""Separate AutoGen's leading thought stream from user-facing answer deltas.

The final Response remains authoritative: some providers correct streamed text,
and literal markup in a final answer must not be removed by a regex.
"""
import asyncio
from contextlib import aclosing
from io import StringIO

from autogen_agentchat.base import Response
from autogen_agentchat.messages import ModelClientStreamingChunkEvent

from app.services.discussion.model_response import IncompleteStream
from app.services.discussion.stream_hub import StreamHub


class AnswerStream:
    def __init__(self):
        self._state = "prefix"
        self._pending = ""
        self._visible = StringIO()
        self._body = None

    @property
    def content(self) -> str:
        return self._body if self._body is not None else self._visible.getvalue()

    async def collect(self, agent, messages, token, session_id, message_id, run_id):
        """Buffer every visible fragment, but materialize only due previews and the final answer."""
        async with aclosing(agent.on_messages_stream(messages, cancellation_token=token)) as stream:
            async for item in stream:
                if token.is_cancelled():
                    raise asyncio.CancelledError()
                if isinstance(item, ModelClientStreamingChunkEvent):
                    delta = self.feed(item.content or "")
                    if not delta:
                        continue
                    self._visible.write(delta)
                    if StreamHub.chunk_due(session_id, message_id, run_id=run_id):
                        await StreamHub.put(session_id, {
                            "type": "chunk", "msg_id": message_id, "content": self.content,
                        }, run_id=run_id)
                elif isinstance(item, Response) and isinstance(item.chat_message.content, str):
                    self._body = item.chat_message.content
        if token.is_cancelled():
            raise asyncio.CancelledError()
        if self._body is None:
            raise IncompleteStream()

    def feed(self, chunk: str) -> str:
        if self._state == "answer":
            return chunk
        self._pending += chunk
        if self._state == "prefix":
            candidate = self._pending.lstrip().lower()
            if candidate.startswith("<think>"):
                offset = len(self._pending) - len(self._pending.lstrip()) + len("<think>")
                self._pending = self._pending[offset:]
                self._state = "thought"
            elif "<think>".startswith(candidate) and len(self._pending) <= 4096:
                return ""
            else:
                text, self._pending = self._pending, ""
                self._state = "answer"
                return text
        end = self._pending.lower().find("</think>")
        if end < 0:
            # Keep only a possible closing-tag prefix, never the thought body.
            self._pending = self._pending[-(len("</think>") - 1):]
            return ""
        text, self._pending = self._pending[end + len("</think>"):], ""
        self._state = "answer"
        return text
