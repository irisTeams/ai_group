"""按本地 Token 上限切分纯文本和带图表的结构化文档。"""
from itertools import groupby
import json
import re

from app.models.chunk import TokenChunkerConfig
from .splitter import split_delimited, split_sections
from .utils import _take_sentences, num_tokens_from_string


class TokenChunker:
    def __init__(self, config: TokenChunkerConfig | None = None):
        self.config = config or TokenChunkerConfig()

    def chunk(self, fmt: str, payload: str, from_upstream: list[dict] | None = None) -> list[dict]:
        if fmt == "json":
            records = from_upstream if from_upstream is not None else json.loads(payload)
            return self._handle_json(records)
        if fmt == "chunks":
            records = json.loads(payload) if isinstance(payload, str) else payload
            if not isinstance(records, list):
                raise ValueError("分段内容需为列表")
            return list(records)
        if self.config.delimiter_mode == "one":
            return [{"text": payload}]
        return [{"text": part} for part in self._split(payload)]

    def _split(self, text: str) -> list[str]:
        return split_sections(
            [text],
            self.config.chunk_token_size,
            "".join(self.config.delimiters),
            self.config.overlapped_percent,
            force_delimiters=self.config.delimiter_mode == "delimiter",
        )

    def _handle_json(self, records: list[dict]) -> list[dict]:
        if self.config.delimiter_mode == "one":
            return [{"text": " ".join(record.get("text", "") for record in records)}]

        def source(record: dict) -> tuple[bool, list[int]]:
            media = record.get("doc_type_kwd") in ("table", "image")
            return media, record.get("position_int") or []

        chunks = []
        for (media, positions), group in groupby(records, source):
            if media:
                for item in group:
                    kind = item["doc_type_kwd"]
                    chunks.append({
                        "text": item.get("text", ""),
                        "ck_type": kind,
                        "doc_type_kwd": kind,
                        "img_id": item.get("img_id", ""),
                        "position_int": positions,
                    })
                continue

            # 只合并原文位置相同的相邻正文，保留每段引用的页码和坐标。
            text = "".join(item.get("text", "") for item in group)
            for part in self._split(text):
                chunks.append({
                    "text": part, "ck_type": "text", "doc_type_kwd": "text",
                    "img_id": "", "position_int": positions,
                })

        self._add_media_context(chunks)
        if self.config.children_delimiters:
            patterns = self.config.children_delimiters
            expression = patterns[0] if len(patterns) == 1 else "|".join(f"(?:{p})" for p in patterns)
            pattern = re.compile(expression, re.DOTALL)
            children = []
            for chunk in chunks:
                if chunk["ck_type"] == "text":
                    children.extend({**chunk, "text": part} for part in split_delimited(chunk["text"], pattern))
                else:
                    children.append(chunk)
            chunks = children

        return [{
            "text": item["text"],
            "ck_type": item["ck_type"],
            "doc_type_kwd": item["doc_type_kwd"],
            "img_id": item["img_id"],
            "position_int": list(item["position_int"]),
            "tk_nums": num_tokens_from_string(item["text"]),
        } for item in chunks]

    def _add_media_context(self, chunks: list[dict]) -> None:
        budgets = {"table": self.config.table_context_size, "image": self.config.image_context_size}
        if max(budgets.values()) <= 0:
            return
        texts = [item["text"] for item in chunks if item["ck_type"] == "text"]

        def nearby(indices: range, limit: int, from_end: bool) -> str:
            parts = []
            remaining = limit
            for index in indices:
                part = _take_sentences(texts[index], remaining, from_end)
                if not part:
                    break
                parts.append(part)
                remaining -= num_tokens_from_string(part)
                if remaining <= 0 or part != texts[index]:
                    break
            return "".join(reversed(parts) if from_end else parts)

        # 连续图表共享邻近正文，不重复遍历其他图表。
        cursor = 0
        contexts = {}
        for chunk in chunks:
            if chunk["ck_type"] == "text":
                cursor += 1
                contexts.clear()
                continue
            limit = budgets.get(chunk["ck_type"], 0)
            if limit > 0:
                if limit not in contexts:
                    contexts[limit] = (
                        nearby(range(cursor - 1, -1, -1), limit, True),
                        nearby(range(cursor, len(texts)), limit, False),
                    )
                before, after = contexts[limit]
                chunk["text"] = before + chunk["text"] + after
