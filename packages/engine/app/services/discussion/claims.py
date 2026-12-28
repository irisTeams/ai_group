"""Trace claims and objections without treating model output as verified fact."""
import re

from app.services.discussion.citations import citation_spans, markdown_lines, rewrite_citations

DISCUSSION_PROTOCOL_VERSION = 2


_LIST_ITEM = re.compile(r"^(?:[-+*]|\d{1,3}[.)、])\s+")
_CLAIM = re.compile(r"^\[\s*(P\d+-C[1-6])\s*[|｜]\s*(事实|推断|偏好|建议)\s*\]\s*(\S.*)$")
_CHALLENGE = re.compile(r"^\[\s*质疑\s+(P\d+-C[1-6])\s*\]\s*(\S.*)$")
_RESPONSE = re.compile(r"^\[\s*回应\s+(P\d+-C[1-6])\s*[|｜]\s*(修订|保留|撤回|待核实)\s*\]\s*(\S.*)$")
_LINK_MARKER = re.compile(r"^\[\s*(?:(?:质疑|回应)\s*P\d+-C\d+|P\d+-C\d+\s*[|｜])[^\]]*\]\s*(.*)$")


def cited_source_ids(content: str) -> set[str]:
    return {key for _, _, key in citation_spans(content) if not key.startswith("来源")}


def peer_text(content: str, source_ids: set[str]) -> str:
    """Keep run-local evidence IDs for peers. Display numbers are message-local."""
    return rewrite_citations(content, lambda key: f"[{key}]" if key in source_ids else "[来源未核实]")


def _normalize_marker(line: str) -> str:
    # Allow common Markdown decoration, not free-form references in prose.
    line = _LIST_ITEM.sub("", line.strip(), count=1)
    emphasis = line[:2] if line.startswith(("**", "__")) else ""
    line = line[len(emphasis):]
    closing = {"[": "]", "【": "】", "［": "］"}.get(line[:1])
    if not closing or closing not in line:
        return ""
    marker, _, body = line[1:].partition(closing)
    if emphasis:
        if body.startswith(emphasis):
            body = body[len(emphasis):]
        elif body.endswith(emphasis):
            body = body[:-len(emphasis)]
        else:
            return ""
    return f"[{marker}]" + body.lstrip(" ：:\t")


def _lines(content: str):
    # Format examples inside code blocks are not assertions.
    for index, (line, prose) in enumerate(markdown_lines(content)):
        if prose:
            yield index, _normalize_marker(line)


def proposal_reasoning(content: str) -> str:
    """Keep the argument for the primary reviewer without repeating claim lines."""
    markers = {index for index, line in _lines(content) if _CLAIM.match(line)}
    return "\n".join(line for index, line in enumerate(content.splitlines()) if index not in markers).strip()


def extract_claims(content: str, prefix: str, source_ids: set[str]) -> list[dict]:
    claims = {}
    for _, line in _lines(content):
        match = _CLAIM.match(line)
        if not match or not match[1].startswith(prefix + "-C") or match[1] in claims:
            continue
        claims[match[1]] = {
            "id": match[1], "kind": match[2], "text": match[3],
            "source_ids": list(dict.fromkeys(key for _, _, key in citation_spans(match[3]) if key in source_ids)),
        }
    return list(claims.values())


def extract_links(content: str, targets: list[dict], *, response: bool = False) -> dict:
    allowed = {item["id"]: item for item in targets}
    pattern = _RESPONSE if response else _CHALLENGE
    links, invalid, seen = [], [], set()
    for _, line in _lines(content):
        match = pattern.match(line)
        if not match:
            continue
        claim_id = match[1]
        if claim_id not in allowed:
            if claim_id not in invalid:
                invalid.append(claim_id)
            continue
        # A reviewer can raise different objections to the same claim. Deduplicate
        # exact repeated objections, while an author's disposition stays singular.
        identity = claim_id if response else (claim_id, match[2].strip())
        if identity in seen:
            continue
        if not response and len(links) >= 3:
            continue
        seen.add(identity)
        target = allowed[claim_id]
        item = {"claim_id": claim_id, "proposal_message_id": target["message_id"],
                "author_id": target["model_id"], "text": match[3] if response else match[2]}
        if response:
            item.update(disposition=match[2], review_message_ids=target.get("review_message_ids", []))
        links.append(item)
    return {"responses" if response else "challenges": links, "invalid_references": invalid}


def discussion_metadata(content: str, context: dict, sources: list[dict]) -> dict:
    kind = context["kind"]
    result = {"kind": kind, "protocol_version": DISCUSSION_PROTOCOL_VERSION}
    if kind == "proposal":
        result["claims"] = extract_claims(content, context["prefix"], {item["id"] for item in sources})
    elif kind in ("review", "response"):
        result.update(extract_links(content, context.get("targets", []), response=kind == "response"))
        if kind == "review" and context.get("review_target_model_id"):
            result["review_target_model_id"] = context["review_target_model_id"]
            if context.get("review_focus"):
                result["review_focus"] = context["review_focus"]
            visible = {item["id"] for item in sources}
            for challenge in result["challenges"]:
                challenge["source_ids"] = list(dict.fromkeys(
                    key for _, _, key in citation_spans(challenge["text"]) if key in visible))
    return result


def render_discussion_content(content: str, metadata: dict) -> tuple[str, str]:
    """Keep protocol IDs in metadata and validated peer links, not display labels."""
    lines = content.splitlines()
    peers = lines.copy()
    claims = {(item["id"], item["kind"], item["text"]) for item in metadata.get("claims", [])}
    challenges = {(item["claim_id"], item["text"]) for item in metadata.get("challenges", [])}
    responses = {(item["claim_id"], item["disposition"], item["text"]) for item in metadata.get("responses", [])}
    for index, line in _lines(content):
        claim, challenge, response = _CLAIM.match(line), _CHALLENGE.match(line), _RESPONSE.match(line)
        if claim and claim.groups() in claims:
            claims.remove(claim.groups())
            lines[index] = f"**{claim[2]}**　{claim[3]}"
        elif challenge and challenge.groups() in challenges:
            challenges.remove(challenge.groups())
            lines[index] = f"**质疑**　{challenge[2]}"
        elif response and response.groups() in responses:
            responses.remove(response.groups())
            lines[index] = f"**回应 · {response[2]}**　{response[3]}"
        elif unlinked := _LINK_MARKER.match(line):
            # A fabricated withdrawal, self-review or duplicate disposition
            # must not look like an accepted action to another participant.
            lines[index] = "**未核实的意见**　" + unlinked[1]
            peers[index] = "【未建立主张关联，仅供参考】" + unlinked[1]
    return "\n".join(lines), "\n".join(peers)


def render_claim_markers(content: str, metadata: dict) -> str:
    """Readable version of the model's own output."""
    return render_discussion_content(content, metadata)[0]
