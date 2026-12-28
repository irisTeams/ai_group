"""Durable text checkpoints and deltas, independent of Unicode string offsets."""
from dataclasses import dataclass

SNAPSHOT_INTERVAL = 32


@dataclass
class TextState:
    content: str
    sequence: int
    deltas: int = 0


def encode_chunk(event: dict, previous: TextState | None) -> dict:
    content = event.get("content")
    if (previous is None or not isinstance(content, str)
            or previous.deltas >= SNAPSHOT_INTERVAL - 1
            or not content.startswith(previous.content)):
        return event
    return {**{key: value for key, value in event.items() if key != "content"},
            "type": "delta", "delta": content[len(previous.content):], "base_sequence": previous.sequence}


def advance_text(previous: TextState | None, event: dict) -> TextState | None:
    if event.get("type") in ("chunk", "complete", "error") and isinstance(event.get("content"), str):
        return TextState(event["content"], event["sequence"])
    if event.get("type") == "delta":
        if previous is None or event.get("base_sequence") != previous.sequence or not isinstance(event.get("delta"), str):
            raise ValueError("Text delta is missing its durable predecessor")
        return TextState(previous.content + event["delta"], event["sequence"], previous.deltas + 1)
    return previous


def remember_text(states: dict[str, TextState], event: dict):
    message_id = event.get("msg_id")
    if not message_id:
        return
    if event.get("type") in ("complete", "error"):
        states.pop(message_id, None)
    elif event.get("type") in ("chunk", "delta"):
        state = advance_text(states.get(message_id), event)
        if state is not None:
            states[message_id] = state


async def read_text_state(db, run_id: str, message_id: str, through: int | None = None) -> TextState | None:
    """Reconstruct at most one checkpoint interval, also accepting legacy chunks."""
    from sqlalchemy import select
    from app.models.research import RunEvent

    conditions = [RunEvent.run_id == run_id, RunEvent.payload["msg_id"].as_string() == message_id]
    if through is not None:
        conditions.append(RunEvent.sequence <= through)
    checkpoint = await db.scalar(select(RunEvent).where(*conditions,
        RunEvent.payload["type"].as_string() == "chunk",
        RunEvent.payload["content"].as_string().is_not(None))
        .order_by(RunEvent.sequence.desc()).limit(1))
    if checkpoint is None:
        return None
    state = advance_text(None, checkpoint.payload)
    deltas = (await db.scalars(select(RunEvent).where(*conditions,
        RunEvent.sequence > checkpoint.sequence, RunEvent.payload["type"].as_string() == "delta")
        .order_by(RunEvent.sequence))).all()
    try:
        for item in deltas:
            state = advance_text(state, item.payload)
    except ValueError:
        # Never fabricate a suffix after an incomplete/corrupted persisted chain.
        return None
    return state
