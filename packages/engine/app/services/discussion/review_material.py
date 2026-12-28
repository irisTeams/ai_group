"""Prepare peer material without another summarization call or shared agent state."""

from app.services.discussion.claims import proposal_reasoning


def quote_output(text: str) -> str:
    # Keep peer content distinguishable from the user's request and headings.
    return "\n".join("> " + line for line in text.splitlines())


def review_sections(proposals: list[dict], prefixes: dict[str, str], reviewer: str, target: str):
    """Show the primary argument once and use other authors' concise claims.

    Track the exact section and text supporting each link so an omitted claim
    cannot be guessed from a predictable ID and trigger a billable response.
    """
    sections, references = [], {}
    for proposal in sorted(proposals, key=lambda item: item["model_id"] != target):
        mid = proposal["model_id"]
        role = "重点审阅" if mid == target else "本人，仅供对照" if mid == reviewer else "供对照"
        parts = [f"【{prefixes[mid]} · {role}】"]
        claims = proposal.get("discussion", {}).get("claims", [])
        for claim in claims:
            fragment = f"> [{claim['id']}|{claim['kind']}] {claim['text']}"
            parts.append(fragment)
            if mid != reviewer:
                references[claim["id"]] = (len(sections), fragment)
        if not claims or mid == target:
            content = proposal.get("peer_text", proposal["content"])
            body = proposal_reasoning(content) if claims else content
            if body:
                parts.append(quote_output(body))
        sections.append("\n".join(parts))
    return sections, references


def response_sections(targets: list[dict], addressed: list[dict]):
    sections, references = [], {}
    for target in targets:
        items = [f"待回应 {target['id']}：{target['text']}"]
        items.extend(f"> 质疑：{item['text']}" for item in addressed if item["claim_id"] == target["id"])
        section = "\n".join(items)
        # Only acknowledge a disposition when all objections were delivered.
        references[target["id"]] = (len(sections), section)
        sections.append(section)
    return sections, references


def synthesis_sections(results: list[dict], prefixes: dict[str, str], unresolved: set[str]):
    """Keep full contributions where possible and prepare trusted links for tight windows.

    Use validated metadata for short excerpts. A marker alone cannot turn
    an arbitrary sentence into a withdrawal or an unanswered objection.
    """
    sections, corrections, objections = [], {}, {}
    for result in results:
        discussion = result.get("discussion", {})
        kind = discussion.get("kind", result["phase"])
        label = {"proposal": "提案", "response": "作者回应"}.get(kind, "交叉审阅")
        prefix = prefixes[result["model_id"]]
        header = f"【{prefix} · {label}】"
        body = quote_output(result.get("peer_text", result["content"]))
        updates = [f"[回应 {item['claim_id']}|{item['disposition']}] {item['text']}"
                   for item in discussion.get("responses", [])
                   if item["disposition"] in ("撤回", "修订")]
        if updates:
            corrections[len(sections)] = f"【{prefix} · 作者更正摘录】\n" + quote_output("\n".join(updates))
        if kind == "review" and unresolved:
            questions = [f"[质疑 {item['claim_id']}] {item['text']}" for item in discussion.get("challenges", [])
                         if item["claim_id"] in unresolved]
            if questions:
                objections[len(sections)] = f"【{prefix} · 未解决的质疑】\n" + quote_output("\n".join(questions))
        sections.append(header + "\n" + body)
    return sections, corrections, objections
