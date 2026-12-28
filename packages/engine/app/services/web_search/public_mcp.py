"""Read only the web search tools of two fixed, stateless public MCP services."""
import json
import re


def request_body(provider: str, query: str, count: int) -> dict:
    if provider == "exa":
        name, arguments = "web_search_exa", {"query": query, "numResults": count}
    else:
        name = "web_search"
        arguments = {"objective": "Find primary sources and reliable evidence relevant to the search terms.",
                     "search_queries": [query]}
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}


def _tool_result(body: bytes) -> dict:
    text = body.decode("utf-8-sig").strip()
    # Only CR and LF delimit SSE. Unicode separators can be part of a page excerpt.
    if text.startswith("{"):
        frames = [text]
    else:
        blocks = text.replace("\r\n", "\n").replace("\r", "\n").split("\n\n")
        frames = ("\n".join(line[5:].lstrip(" ") for line in block.split("\n")
                            if line.startswith("data:")) for block in blocks)
    for frame in frames:
        if not frame or frame == "[DONE]":
            continue
        rpc = json.loads(frame)
        if not isinstance(rpc, dict) or rpc.get("id") != 1:
            continue
        result = rpc.get("result")
        if rpc.get("error") or not isinstance(result, dict) or result.get("isError"):
            raise ValueError("MCP tool unavailable")
        return result
    raise ValueError("MCP result missing")


def _exa_rows(text: str) -> list[dict]:
    rows = []
    for block in re.split(r"\n---\s*\n(?=Title:)", text.replace("\r\n", "\n")):
        header, marker, excerpt = block.partition("Highlights:")
        if not marker:
            header, marker, excerpt = block.partition("Text:")
        if not marker:
            continue
        fields = dict(re.findall(r"^(Title|URL|Published):[ \t]*(.*)$", header, re.MULTILINE))
        if fields.get("URL"):
            rows.append({"title": fields.get("Title"), "url": fields["URL"],
                         "date": fields.get("Published"), "content": excerpt})
    return rows


def read_results(body: bytes, provider: str) -> dict:
    result = _tool_result(body)
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and isinstance(structured.get("results"), list):
        return structured
    contents = result.get("content")
    if not isinstance(contents, list):
        raise ValueError("Missing MCP content")
    for item in contents:
        if not isinstance(item, dict) or item.get("type") != "text":
            continue
        text = item.get("text")
        if not isinstance(text, str):
            continue
        if provider == "exa":
            rows = _exa_rows(text)
            if rows or text.strip().lower().startswith("no results"):
                return {"results": rows}
        else:
            data = json.loads(text)
            if isinstance(data, dict) and isinstance(data.get("results"), list):
                return data
    raise ValueError("Unexpected MCP response")
