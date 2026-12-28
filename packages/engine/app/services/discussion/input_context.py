"""Account for all input sections and reserve output before calling a model."""
from app.services.attachments.policy import MIN_DOCUMENT_TOKENS
from app.services.discussion.context import count_tokens, local_encoder
from app.services.discussion.history_compaction import MAX_HISTORY_INPUT, fit_history, message_cost
from app.services.discussion.claims import cited_source_ids, peer_text
from app.services.web_search.research import evidence_context
from app.services.discussion.evidence_allocation import fit_evidence


class ContextLimitError(ValueError):
    error_code = "context_limit"


def output_budget(context_window: int, configured: int = 8192) -> int:
    return max(128, min(configured, context_window // 4))


def generation_capacity(*, context_window: int, system_prompt: str, question: str, image_tokens: int,
                        desired_output: int, allowance: int | None, has_discussion: bool = False,
                        history: list[dict] | None = None, has_sources: bool = False,
                        requested_prior_documents: int = 0, current_documents: int = 0):
    """Leave space for the question before reserving an ideal output share."""
    fixed = count_tokens(system_prompt) + count_tokens(question) + image_tokens
    required = fixed + 450
    if history:
        # A long system prompt and a full ideal output can squeeze a follow-up
        # down to a handful of tokens. Leave room for the recent pair and facts.
        required += min(384, sum(message_cost(item, 0) for item in history))
    if has_discussion:
        required += 256
    if has_sources:
        required += 256
    if requested_prior_documents:
        # Use the reader's minimum quota and the same reservations as
        # attachment_capacity. Do not crowd out a file the user named
        # simply to hold space for the model's ideal answer length.
        share = 90 - 40 * has_discussion - 20 * has_sources
        files = current_documents + requested_prior_documents
        minimum = (MIN_DOCUMENT_TOKENS * files * 100 + share - 1) // share
        required = max(required, fixed + 500 + minimum)
    output = min(desired_output, max(128, int(context_window * .85) - 256 - required))
    if allowance is None:
        return output, None
    output = min(output, max(128, int(allowance * .45)), max(128, int(allowance - required * 1.25 - 256)))
    # Match the role, serialization and token safety margins at dispatch.
    return output, max(0, int((allowance - output - 256) / 1.25))


def attachment_capacity(*, context_window, system_prompt, question, output, image_tokens=0,
                        max_input_tokens=None, has_discussion=False, has_sources=False):
    capacity = int(context_window * .85) - output - 256 - image_tokens
    if max_input_tokens is not None:
        capacity = min(capacity, max_input_tokens - image_tokens)
    spare = max(0, capacity - count_tokens(system_prompt) - count_tokens(question) - 500)
    reserved = min(20000, int(spare * .4)) if has_discussion else 0
    reserved += int(spare * .2) if has_sources else 0
    reserved += min(4000, int(spare * .1))
    return max(0, spare - reserved)


def excerpt(text: str, tokens: int) -> str:
    """Bound optional text, explicitly marking omission; keep both ends."""
    if count_tokens(text) <= tokens:
        return text
    marker = "\n[中间内容因本阶段预算省略；完整原文保留在会话中]\n"
    low, high = 0, len(text)
    while low < high:
        size = (low + high + 1) // 2
        head = size * 3 // 4
        tail = size - head
        candidate = text[:head] + marker + (text[-tail:] if tail else "")
        if count_tokens(candidate) <= tokens:
            low = size
        else:
            high = size - 1
    head, tail = low * 3 // 4, low - low * 3 // 4
    return text[:head] + marker + (text[-tail:] if tail else "") if low else ""


def _fit_linked_excerpt(packet: str, capacity: int) -> str:
    """One long justification must not hide a second, concise correction or question."""
    if count_tokens(packet) <= capacity:
        return packet
    header, *lines = packet.splitlines()
    remaining = max(0, capacity - count_tokens(header) - 2 * len(lines))
    excerpts = [""] * len(lines)
    for rank, (cost, index) in enumerate(sorted((count_tokens(line), i) for i, line in enumerate(lines))):
        quota = remaining // (len(lines) - rank)
        if cost <= quota or cost <= min(64, remaining):
            clipped = lines[index]
        else:
            # Keep the complete disposition and claim ID or omit this line.
            marker, _, body = lines[index].partition("] ")
            prefix = marker + "] "
            text = excerpt(body, quota - count_tokens(prefix))
            clipped = prefix + text if text else ""
        excerpts[index] = clipped
        remaining -= count_tokens(clipped)
    return "\n".join([header, *filter(None, excerpts)]) if any(excerpts) else ""


def fit_input(*, context_window: int, system_prompt: str, question: str, history: list[dict], sources: list[dict],
              image_tokens: int = 0, image_token_cost: int = 4096, max_input_tokens: int | None = None,
              reserved_output_tokens: int | None = None, discussion_sections: list[str] | None = None,
              correction_sections: dict[int, str] | None = None,
              objection_sections: dict[int, str] | None = None,
              discussion_references: dict[str, tuple[int, str]] | None = None, whole_sections: bool = False,
              primary_review: bool = False):
    # Tokenizers differ across providers; leave a margin in addition to the output reserve.
    output = reserved_output_tokens if reserved_output_tokens is not None else output_budget(context_window)
    budget = int(context_window * 0.85) - output - 256 - image_tokens
    if max_input_tokens is not None:
        budget = min(budget, max_input_tokens - image_tokens)
    required = count_tokens(system_prompt) + count_tokens(question) + 300
    if required > budget and max_input_tokens is not None and max_input_tokens - image_tokens <= budget:
        from app.services.discussion.budget import BudgetExceeded
        raise BudgetExceeded("本阶段分配的预算不足以容纳问题和必要约束，本次未调用；请减少参与模型、精简附件或提高整轮预算。")
    if required > budget:
        raise ContextLimitError("本轮问题、项目约束或讨论原文超出模型上下文预算，请精简资料或使用更大上下文的模型")
    remaining = budget - required
    compressed = 0
    history_cost = min(MAX_HISTORY_INPUT, sum(message_cost(item, image_token_cost) for item in history))
    # Protect a useful follow-up even under a large evidence/peer transcript.
    # This is one shared reservation, not a percentage of a percentage.
    history_reserve = min(history_cost, max(min(1024, remaining // 4), int(remaining * .15)))
    visibility = {}
    base_question = question
    if discussion_sections:
        full_sections = '\n\n'.join(discussion_sections)
        evidence_cost = count_tokens(evidence_context(sources, max_chars=None)) if sources else 0
        # Keep some room for the previous question in a follow-up discussion.
        available = max(0, remaining - history_reserve - 20)
        if count_tokens(full_sections) + evidence_cost <= available:
            sections = discussion_sections
        else:
            # Reserve only what evidence actually needs; use spare capacity for
            # full peer opinions instead of compressing small sections too.
            remaining_sections = max(0, available - min(evidence_cost, int(available * .35)))
            quotas = [0] * len(discussion_sections)
            costs = [count_tokens(section) for section in discussion_sections]
            # Preserve changes to the original recommendation before open
            # objections. Leave at least half the transcript for its reasoning.
            protected = remaining_sections // 2
            if primary_review:
                # The first section contains the assigned proposal. Retain the
                # argument before dividing the balance among comparison seats.
                quotas[0] = min(costs[0], protected)
                remaining_sections -= quotas[0]
                protected -= quotas[0]
            linked = {}
            for group in (correction_sections, objection_sections):
                if not group:
                    continue
                linked.update(group)
                ranked = sorted((min(costs[i], count_tokens(text)), i) for i, text in group.items())
                for rank, (cost, i) in enumerate(ranked):
                    quotas[i] = min(cost, protected // (len(ranked) - rank))
                    protected -= quotas[i]
                    remaining_sections -= quotas[i]
            gaps = [(cost - quotas[i], i) for i, cost in enumerate(costs)]
            if not whole_sections:
                gaps.sort()
            for index, (cost, position) in enumerate(gaps):
                # An author's truncated packet could falsely mark a group of
                # objections as answered. Pass complete packets or leave open.
                if whole_sections:
                    extra = cost if cost <= remaining_sections else 0
                else:
                    extra = min(cost, remaining_sections // (len(discussion_sections) - index))
                quotas[position] += extra
                remaining_sections -= extra
            sections = []
            for i, section in enumerate(discussion_sections):
                if costs[i] <= quotas[i]:
                    sections.append(section)
                elif i in linked:
                    sections.append(_fit_linked_excerpt(linked[i], quotas[i]))
                else:
                    sections.append(excerpt(section, quotas[i]))
        if not any(section.strip() for section in sections):
            message = "本阶段没有足够空间传入讨论内容，请提高预算、精简附件或使用更大上下文的模型。"
            if max_input_tokens is not None and budget == max_input_tokens - image_tokens:
                from app.services.discussion.budget import BudgetExceeded
                raise BudgetExceeded(message)
            raise ContextLimitError(message)
        if discussion_references:
            visible = [key for key, (index, fragment) in discussion_references.items() if fragment in sections[index]]
            visibility = {"visible_claim_ids": visible,
                          "omitted_claim_ids": [key for key in discussion_references if key not in visible]}
        compressed = sum(a != b for a, b in zip(discussion_sections, sections))
        rendered_sections = "\n\n".join(section for section in sections if section)
        question += "\n\n" + rendered_sections
        remaining = budget - count_tokens(system_prompt) - count_tokens(question) - 300
    evidence_budget = max(0, remaining - history_reserve)
    preferred_ids = cited_source_ids(rendered_sections) if discussion_sections else set()
    selected_sources, evidence = fit_evidence(sources, evidence_budget, preferred_ids=preferred_ids)
    selected_ids = {item["id"] for item in selected_sources}
    source_lengths = {item["id"]: len(item["excerpt"]) for item in sources}
    if discussion_sections:
        question = base_question + "\n\n" + peer_text(rendered_sections, selected_ids)
    omitted_ids = [key for key in source_lengths if key not in selected_ids]
    if omitted_ids:
        question += ("\n本轮仅附部分资料，其余未核实。" if selected_ids
                     else "\n本轮未能附上资料原文，不能据此声称已核实。")
    current = question + ("\n\n" + evidence if evidence else "")
    total = count_tokens(system_prompt) + count_tokens(current) + 128
    selected_history, history_tokens = fit_history(history, budget - total, image_token_cost, question=base_question)
    total += history_tokens + image_tokens
    return current, selected_history, selected_sources, {
        "estimated_input_tokens": total, "reserved_output_tokens": output,
        "compressed_discussion_sections": compressed, **visibility,
        "context_window": context_window, "omitted_history_messages": len(history) - len(selected_history),
        "included_history_rounds": sorted({item["round"] for item in selected_history
                                            if isinstance(item.get("round"), int)}),
        "compressed_history_messages": sum(bool(item.get("_compressed")) for item in selected_history),
        "summarized_history_rounds": sorted({item["round"] for item in selected_history
                                              if item.get("_compressed") and isinstance(item.get("round"), int)}),
        "history_input_tokens": history_tokens,
        "omitted_source_ids": omitted_ids,
        "truncated_source_ids": [item['id'] for item in selected_sources
                                 if len(item['excerpt']) < source_lengths[item["id"]]],
        "source_visible_chars": {item["id"]: len(item["excerpt"]) for item in selected_sources},
        "token_estimator": ("本地 cl100k_base 分词" if local_encoder() is not None else "本地 UTF-8 字节保守估算")
                           + "，预留 15% 窗口余量，另计图片与输出。发送前复核序列化消息，实际用量以模型返回为准。",
    }
