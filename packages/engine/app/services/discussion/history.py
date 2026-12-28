"""Shared, round-scoped history for single answers and multi-model discussions."""
import asyncio
from dataclasses import dataclass, field

from autogen_core.model_context import UnboundedChatCompletionContext
from autogen_core.models import AssistantMessage
from fastapi import HTTPException

from app.repositories.attachments import history_files, history_payloads
from app.repositories.memory_history import expand_history_exclusions
from app.repositories.sessions import context_message_signals, context_message_text, context_messages
from app.services.attachments.parser import attachment_text, model_message
from app.services.attachments.policy import MAX_TOTAL_BYTES, MIN_DOCUMENT_TOKENS
from app.services.discussion.attachment_scope import prior_attachments, requested_rounds
from app.services.discussion.context import count_tokens
from app.services.discussion.history_compaction import highlights, message_cost, question_terms
from app.services.models.input_policy import accepts_images, image_token_reserve, image_transport_limits, validate_model_messages


# Text is read once per run, not per model, stage or attachment. A question can
# itself contain 100,000 characters. Keep multiple long turns eligible while
# bounding the amount of text examined on a follow-up to a book-length chat.
MAX_BODY_CHARS = 1_500_000
MAX_BODIES = 768
MAX_BATCH_CHARS = 180_000
MAX_PEER_CHARS = 128_000
MAX_PEERS = 48


@dataclass
class SessionHistory:
    messages: list[dict] = field(default_factory=list)
    documents: list = field(default_factory=list)
    _ranked_documents: list = field(default_factory=list, repr=False)
    requested_prior_documents: int = 0
    file_rounds: dict[str, int] = field(default_factory=dict)
    total: int = 0
    images: int = 0
    _payloads: dict = field(default_factory=dict, repr=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    async def _resolve(self, factory, references):
        if not references:
            return []
        # Parallel seats share one bounded, run-local cache. No ORM session is
        # held open while a provider processes the data.
        async with self._lock:
            missing = [item for item in references if item.id not in self._payloads]
            if missing:
                async with factory() as db:
                    self._payloads.update(await history_payloads(db, missing))
            return [self._payloads[item.id] for item in references if item.id in self._payloads]

    async def prepare_files(self, factory, reader, current, question, model, client, budget, phase, capacity, token):
        # Reserve current uploads before considering older documents.
        current_count = sum(file.kind == "document" for file in current)
        slots = max(0, capacity // MIN_DOCUMENT_TOKENS - current_count)
        selected, remaining_bytes = [], MAX_TOTAL_BYTES
        for item in self._ranked_documents:
            if len(selected) >= slots:
                break
            if item.size <= remaining_bytes:
                selected.append(item)
                remaining_bytes -= item.size
        prior = await self._resolve(factory, selected)
        reading, stats = await reader.prepare([*current, *prior], question, model, client, budget, phase, capacity, token)
        if prior and len({stat["name"].casefold() for stat in stats}) < len(stats):
            # The reader emits matching filenames in input order. Do not
            # mutate stored names or let the model guess which version is new.
            labels = [f"第{self.file_rounds[item['id']]}轮" if item["id"] in self.file_rounds else "本轮"
                      for item in stats]
            reading = "\n附件来源按下文出现的先后顺序为 " + "、".join(labels) + "。\n" + reading
        omitted = len(self.documents) - len(prior)
        if omitted:
            reading += (f"\n本阶段有 {omitted} 份历史文档未重读，不得推断其中内容。"
                        "如结论依赖未读资料，请提示用户指定文件名。")
        return reading, stats

    def for_readings(self, history: list[dict], readings: list[dict]) -> list[dict]:
        """Even names of unread historical documents stay out of a model's transcript."""
        if not self.documents:
            return history
        visible = {item["id"] for item in readings}
        selected = []
        for item in history:
            files = item.get("attachments", [])
            available = [file for file in files if file.kind == "image" or file.id in visible]
            if len(available) != len(files):
                item = _with_files(item, available, images_omitted=bool(item.get("_images_omitted")))
            selected.append(item)
        return selected

    async def finalize(self, factory, selected, readings, stats):
        """Record actual history provenance, including documents outside the text window."""
        file_ids = {item["id"] for item in readings if item["id"] in self.file_rounds}
        rounds = {self.file_rounds[key] for key in file_ids}
        stats["included_history_rounds"] = sorted(set(stats["included_history_rounds"]) | rounds)
        stats["omitted_history_messages"] = self.total - len(selected)
        stats["omitted_history_documents"] = len(self.documents) - len(file_ids)
        stats["attachments"] = readings
        images = [file for item in selected for file in item.get("attachments", []) if file.kind == "image"]
        stats["omitted_history_images"] = self.images - len(images)
        if not images:
            return selected
        loaded = {file.id: file for file in await self._resolve(factory, images)}
        messages = []
        for item in selected:
            wanted = [file.id for file in item.get("attachments", []) if file.kind == "image"]
            files = [loaded[key] for key in wanted if key in loaded]
            if len(files) < len(wanted):
                stats["omitted_history_images"] += len(wanted) - len(files)
                item = _with_files(item, files, images_omitted=True)
            messages.append({**item, "attachments": files})
        return messages


async def _body_candidates(db, session_id, rows, terms, requested_rounds):
    primary = [item for item in rows if item.type == "user" or item.phase in ("chat", "aggregation")]
    peers = [item for item in rows if item.type != "user" and item.phase not in ("chat", "aggregation")]
    first = next((item.id for item in primary if item.type == "user"), None)
    latest = rows[-1].round
    signals = {}
    if len(primary) > MAX_BODIES or sum(item.characters for item in primary) > MAX_BODY_CHARS:
        groups = [
            ("更正", "调整为", "改成", "改为", "作废", "决定", "confirmed", "instead"),
            ("预算", "上限", "必须", "不得", "不能", "禁止", "截止", "最迟", "budget", "must", "deadline"),
            ("分歧", "待核实", "未解决", "待验证", "pending", "unresolved"),
        ]
        if terms:
            groups.append(terms)
        signals = await context_message_signals(db, session_id, [item.id for item in primary], tuple(groups))

    def priority(item):
        flags = signals.get(item.id, ())
        score = sum(weight for weight, hit in zip((5, 4, 2, 3), flags) if hit)
        return (item.round != latest, item.round not in requested_rounds, item.id != first,
                -score, -item.round, item.type != "user", item.phase != "proposal")

    selected, chars = [], 0
    for item in sorted(primary, key=priority):
        if len(selected) >= MAX_BODIES:
            break
        if chars + item.characters <= MAX_BODY_CHARS:
            selected.append(item)
            chars += item.characters

    # Primary questions and answers contain far less repetition than old peer
    # transcripts. Named rounds can still outrank newer, unrelated reviews.
    peer_chars = 0
    for item in sorted(peers, key=priority)[:MAX_PEERS]:
        if peer_chars + item.characters <= MAX_PEER_CHARS:
            selected.append(item)
            peer_chars += item.characters
    return selected


def _batches(items):
    batch, chars = [], 0
    for item in items:
        if batch and (len(batch) >= 24 or chars + item.characters > MAX_BATCH_CHARS):
            yield batch
            batch, chars = [], 0
        batch.append(item)
        chars += item.characters
    if batch:
        yield batch


def _prepare_batch(batch, contents, files, requested, terms, requested_rounds, eligible):
    for item in batch:
        if item.id not in contents:
            continue
        available = files.get(item.id, [])
        attachments = [file for file in available if file.id in eligible]
        images_omitted = any(file.kind == "image" and file.id not in eligible for file in available)
        role = "用户" if item.type == "user" else {
            "proposal": "AI 提案", "debate": "AI 讨论", "aggregation": "汇总建议",
        }.get(item.phase, "AI 回答")
        body = contents[item.id]
        plain = f"【第{item.round}轮·{role}】\n{body}"
        if len(available) < len(requested.get(item.id, [])):
            plain += "\n[部分历史附件已不可用，不能视为已读取。]"
        content = plain + attachment_text(attachments, manifest=True)
        if images_omitted:
            content += "\n[部分历史图片本轮未重读，不得推断其内容。]"
        # Never extract from the synthetic manifest or read attachment bodies to
        # make summaries. The attachment reader tracks those separately.
        yield {"role": "user" if item.type == "user" else "assistant", "model_id": item.model_id,
               "round": item.round, "phase": item.phase, "content": content, "attachments": attachments,
               "_body": body, "_plain": plain, "_tokens": count_tokens(content), "_requested": item.round in requested_rounds,
               "_images_omitted": images_omitted, "_quotes": highlights(body, item.type == "user", terms)}


async def load_history(db, session_id: str, before_round: int, snapshot: dict, *, question: str = "",
                       current=()) -> SessionHistory:
    excluded = {item["round"] for item in snapshot.get("excluded_history_rounds", [])
                if item["session_id"] == session_id}
    rows = [item for item in await context_messages(db, session_id, before_round)
            if item.round not in excluded and item.status not in {"failed", "cancelled", "interrupted", "streaming"}]
    result = SessionHistory(total=len(rows))
    if not rows:
        return result
    requested = {item.id: [file["id"] for file in item.attachments] for item in rows if item.attachments}
    files = await history_files(db, requested)
    manifests = [file for group in files.values() for file in group]
    result.documents = [file for file in manifests if file.kind == "document"]
    result.images = sum(file.kind == "image" for file in manifests)
    result.file_rounds = {file.id: item.round for item in rows for file in files.get(item.id, [])}
    terms = question_terms(question)
    mentioned = requested_rounds(question)
    ranked = prior_attachments(manifests, current, result.file_rounds, question, mentioned)
    result._ranked_documents = [file for file in ranked if file.kind == "document"]
    # Only files that survived scope and version selection can claim space.
    question_folded = question.casefold()
    result.requested_prior_documents = sum(
        file.filename.casefold() in question_folded or result.file_rounds[file.id] in mentioned
        for file in result._ranked_documents)
    eligible = {file.id for file in ranked}
    blocked = {(session_id, number) for key, number in result.file_rounds.items() if key not in eligible}
    if blocked:
        # A previous model may have quoted an unselected file in a later
        # answer. Filter before fetching text or extracting highlights. Keep
        # the user's own constraints and the original archive unchanged.
        blocked = await expand_history_exclusions(db, None, blocked, session_id=session_id)
        rows = [row for row in rows if row.type == "user" or (session_id, row.round) not in blocked]
    if not rows:
        return result
    ordered = await _body_candidates(db, session_id, rows, terms, mentioned)
    for batch in _batches(ordered):
        contents = await context_message_text(db, session_id, [item.id for item in batch])
        prepared = _prepare_batch(batch, contents, files, requested, terms, mentioned, eligible)
        if sum(map(len, contents.values())) > 16_000:
            result.messages.extend(await asyncio.to_thread(list, prepared))
        else:
            result.messages.extend(prepared)
    # Timestamps may be identical (especially on MySQL). A random UUID must
    # never move a peer's review after the decision or before the question.
    phase_order = {"proposal": 1, "debate": 2, "chat": 3, "aggregation": 3}
    result.messages.sort(key=lambda item: (
        item["round"], 0 if item["role"] == "user" else phase_order.get(item["phase"], 2)))
    return result


def _with_files(item: dict, files: list, *, images_omitted: bool) -> dict:
    content = item.get("_plain", item["content"]) + attachment_text(files, manifest=True)
    if images_omitted:
        content += "\n[部分历史图片本轮未重读，不得推断其内容。]"
    return {**item, "content": content, "_tokens": count_tokens(content), "_images_omitted": images_omitted,
            "attachments": files}


def select_history(history: list[dict], model_id: str, context_window: int, *, model=None, current=()) -> list[dict]:
    """Rank once per model. Defer compaction until the actual per-stage capacity is known."""
    if not history or context_window <= 0:
        return []
    latest = history[-1]["round"]

    def priority(index):
        item = history[index]
        current = item["round"] == latest
        if item.get("_requested") and not current:
            return (2, -item["round"], 0)
        if item["role"] == "user":
            return (0 if current else 3, -item["round"], 0)
        if item["phase"] in ("chat", "aggregation"):
            return (1 if current else 3, -item["round"], 1)
        if current and item.get("model_id") == model_id and item["phase"] == "proposal":
            return (2, 0, -index)
        return (4, -item["round"], -index)

    ranked = [{**item, "_priority": priority(i)} for i, item in enumerate(history)]
    if model is not None:
        slots = image_transport_limits(model)["images"] if accepts_images(model) else 0
        slots = max(0, slots - sum(file.kind == "image" for file in current))
        for i in sorted(range(len(history)), key=priority):
            images = [file for file in ranked[i].get("attachments", []) if file.kind == "image"]
            if len(images) > slots:
                documents = [file for file in ranked[i]["attachments"] if file.kind == "document"]
                ranked[i] = _with_files(ranked[i], [*documents, *images[:slots]], images_omitted=True)
            slots = max(0, slots - len(images))
    return ranked


def model_history_context(history: list[dict], model, current: list, system_prompt: str,
                          stats: dict) -> UnboundedChatCompletionContext:
    """AutoGen converts *every* inbound TextMessage to UserMessage, regardless of source.

    Seed the already budgeted history with native roles, leaving only the new
    question as agent input. A fresh instance is required for every stage.
    """
    def convert(items):
        messages = []
        for item in items:
            if item.get("role") == "assistant":
                messages.append(AssistantMessage(content=item["content"], source="assistant"))
            else:
                message = model_message(item["content"], item.get("attachments", []), model=model)
                messages.append(message.to_model_message())
        validate_model_messages(model, [*messages, *current], system_prompt)
        return messages

    try:
        messages = convert(history)
    except (HTTPException, OSError) as exc:
        # PNG bytes after SDK conversion can exceed a gateway's request limit.
        # Historical media is optional. Current media must still pass the guard.
        count = sum(file.kind == "image" for item in history for file in item.get("attachments", []))
        if not count or (isinstance(exc, HTTPException) and exc.status_code not in (400, 413)):
            raise
        history = [_with_files(item, [], images_omitted=True) if
                   any(file.kind == "image" for file in item.get("attachments", [])) else item for item in history]
        messages = convert(history)
        stats["omitted_history_images"] += count
    image_cost = image_token_reserve(model)
    actual = sum(message_cost(item, image_cost) for item in history)
    stats["estimated_input_tokens"] += actual - stats["history_input_tokens"]
    stats["history_input_tokens"] = actual
    return UnboundedChatCompletionContext(initial_messages=messages)
