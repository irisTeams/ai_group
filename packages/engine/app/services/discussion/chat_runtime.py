"""Cancellation handles for text chats, shared by send and stop routes."""
from autogen_core import CancellationToken


class ChatRuntime:
    _tokens: dict[tuple[str, str | None], CancellationToken] = {}

    @classmethod
    def start(cls, session_id: str, run_id: str | None = None) -> CancellationToken:
        token = CancellationToken()
        cls._tokens[(session_id, run_id)] = token
        return token

    @classmethod
    def get(cls, session_id: str, run_id: str | None = None) -> CancellationToken:
        return cls._tokens.get((session_id, run_id)) or cls.start(session_id, run_id)

    @classmethod
    def cancel(cls, session_id: str, run_id: str | None = None) -> bool:
        token = cls._tokens.get((session_id, run_id))
        if token is None:
            return False
        token.cancel()
        return True

    @classmethod
    def finish(cls, session_id: str, run_id: str | None = None) -> None:
        cls._tokens.pop((session_id, run_id), None)
