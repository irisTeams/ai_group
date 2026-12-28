"""本地分词、原文还原和分段接口边界。"""
from copy import deepcopy
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.models.chunk import TokenChunkerConfig
from app.routers.chunking_api import router
from app.services.chunking import splitter
from app.services.chunking.title_chunker import TitleChunker, resolve_title_levels
from app.services.chunking.token_chunker import TokenChunker
from app.services.discussion import context


ROUTES = ("naive-merge", "token-chunk", "title-chunk")


class ChunkRouteTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = FastAPI()
        app.include_router(router)
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1")
        self.addAsyncCleanup(self.client.aclose)
        download = self.enterContext(patch("tiktoken.load.read_file", side_effect=AssertionError("network")))
        self.addCleanup(download.assert_not_called)

    async def request(self, route, text, **options):
        return await self.client.post("/api/chunk/" + route, json={"text": text, **options})

    async def chunks(self, route, text, **options):
        response = await self.request(route, text, **options)
        self.assertEqual(response.status_code, 200, response.text[:150])
        data = response.json()
        self.assertEqual(data["count"], len(data["chunks"]))
        self.assertTrue(all(data["chunks"]))
        for part in data["chunks"]:
            self.assertLessEqual(context.count_uncached_tokens(part), options.get("chunk_token_num", 512))
        return data["chunks"]

    async def test_unicode_and_whitespace_round_trip_with_or_without_local_encoder(self):
        text = ("  課程總價 4,800 元。🧪测试 Mixed Case!  \r\n\n"
                "组合字符 e\u0301、罕见字𠮷、标签 <|endoftext|> 及链接 https://example.invalid/\n") * 23
        for route in ROUTES:
            with self.subTest(route=route):
                parts = await self.chunks(route, text, chunk_token_num=27)
                self.assertGreater(len(parts), 1)
                self.assertEqual("".join(parts), text)
                with patch.object(context, "_local_encoder", return_value=None):
                    parts = await self.chunks(route, text, chunk_token_num=17)
                    self.assertEqual("".join(parts), text)
                    self.assertTrue(all(len(part.encode()) <= 17 for part in parts))

    async def test_title_sections_keep_preamble_blank_lines_and_fenced_examples(self):
        expected = [
            "前言。\r\n\r\n", "# 课程\r\n正文\r\n",
            "## 安排\r\n```text\r\n# 示例\r\n```\r\n",
            "第二章 预算\r\n费用说明。\r\n", "第一节 交通费\r\n自付",
        ]
        self.assertEqual(await self.chunks("title-chunk", "".join(expected)), expected)
        source = "提案 A\n说明部分\n无标题也需要索引。"
        self.assertEqual(await self.chunks("title-chunk", source), [source])
        records = [{"text": line} for line in source.splitlines()]
        self.assertEqual(TitleChunker().chunk(records), [source])
        self.assertEqual(resolve_title_levels([{"text": "# 一级"}, {"text": "### 三级"}])["levels"], [1, 3])

    async def test_literals_are_not_regex_and_keep_exact_original_delimiters(self):
        for route in ROUTES:
            result = await self.chunks(route, "甲.*乙.*末尾", delimiter="`.*`")
            self.assertEqual(result, ["甲.*", "乙.*", "末尾"])
            text = "a" * 3000 + "!"
            self.assertEqual("".join(await self.chunks(route, text, delimiter="`(a+)+$`")), text)

    async def test_overlap_is_bounded_and_always_consumes_new_text(self):
        with patch.object(context, "_local_encoder", return_value=None):
            for route in ROUTES:
                parts = await self.chunks(route, "abcdefghijklmnop", chunk_token_num=6, overlapped_percent=33.5)
                self.assertEqual(parts, ["abcdef", "efghij", "ijklmn", "mnop"])
                parts = await self.chunks(route, "a🌞b🌙", chunk_token_num=4, overlapped_percent=99.99)
                self.assertEqual(parts, ["a", "🌞", "b", "🌙"])
                tiny = await self.request(route, "😄", chunk_token_num=1)
                self.assertEqual(tiny.status_code, 422)
                self.assertIn("单个字符", tiny.json()["detail"])

    async def test_highly_compressible_text_uses_actual_chunk_size_for_overlap(self):
        text = "x" * 32_000
        parts = await self.chunks("token-chunk", text, chunk_token_num=8192, overlapped_percent=50)
        self.assertLessEqual(sum(map(len, parts)), 3 * len(text))
        with patch.object(context, "_local_encoder", return_value=None):
            parts = await self.chunks("naive-merge", "abc\r\nxyz", chunk_token_num=4)
            self.assertEqual(parts, ["abc", "\r\n", "xyz"])

    async def test_validation_rejects_invalid_sizes_percentages_and_large_expansion(self):
        for options in (
            {"chunk_token_num": 0}, {"chunk_token_num": -1}, {"chunk_token_num": splitter.MAX_CHUNK_TOKENS + 1},
            {"overlapped_percent": -1}, {"overlapped_percent": 100}, {"overlapped_percent": "NaN"},
            {"delimiter": "，" * (splitter.MAX_DELIMITER_CHARS + 1)},
        ):
            with self.subTest(options=options):
                self.assertEqual((await self.request("token-chunk", "一段", **options)).status_code, 422)
        self.assertEqual((await self.request("title-chunk", " \n\t")).status_code, 400)
        large = await self.request("title-chunk", "x" * (splitter.MAX_TEXT_CHARS + 1))
        self.assertEqual(large.status_code, 413)
        self.assertLess(len(large.content), 200)
        with patch.object(context, "_local_encoder", return_value=None):
            output = await self.request("token-chunk", "a" * (splitter.MAX_CHUNKS + 1), chunk_token_num=1)
            self.assertEqual(output.status_code, 422)
            with patch.object(splitter, "MAX_OUTPUT_CHARS", 100):
                expanded = await self.request("naive-merge", "a" * 80, chunk_token_num=10, overlapped_percent=90)
                self.assertEqual(expanded.status_code, 422)


class StructuredChunkTests(TestCase):
    def test_malformed_pre_split_input_does_not_turn_into_an_empty_document(self):
        with self.assertRaises(ValueError):
            TokenChunker().chunk("chunks", '{"text": "缺少列表"}')
        self.assertEqual(TokenChunker().chunk("chunks", '[{"text":"原文"}]'), [{"text": "原文"}])

    def test_adjacent_pages_keep_their_own_locations_after_child_splits(self):
        source = [
            {"text": "方案 A。预算。", "position_int": [2, 7, 1, 20, 40]},
            {"text": "方案 B。", "position_int": [3, 8, 4, 20, 40]},
        ]
        config = TokenChunkerConfig(children_delimiters=["。"])
        chunks = TokenChunker(config).chunk("json", "", source)
        self.assertEqual([item["text"] for item in chunks], ["方案 A。", "预算。", "方案 B。"])
        self.assertEqual([item["position_int"][0] for item in chunks], [2, 2, 3])
        chunks[0]["position_int"][0] = -1
        self.assertEqual(chunks[1]["position_int"], source[0]["position_int"])
        self.assertEqual(source[0]["position_int"][0], 2)

    def test_consecutive_media_share_nearby_text_but_respect_each_context_limit(self):
        source = [
            {"text": "abc"},
            {"text": "t", "doc_type_kwd": "table"},
            {"text": "i", "doc_type_kwd": "image"},
            {"text": "t", "doc_type_kwd": "table"},
            {"text": "123"},
            {"text": "i", "doc_type_kwd": "image"},
        ]
        config = TokenChunkerConfig(table_context_size=2, image_context_size=1)
        with patch.object(context, "_local_encoder", return_value=None):
            chunks = TokenChunker(config).chunk("json", "", source)
        self.assertEqual([item["text"] for item in chunks], ["abc", "bct12", "ci1", "bct12", "123", "3i"])

    def test_table_keeps_its_location_and_limits_context_on_each_side(self):
        source = [
            {"text": "abcdefghijkl"},
            {"text": "amount", "doc_type_kwd": "table", "position_int": [3, 7]},
            {"text": "0123456789"},
        ]
        original = deepcopy(source)
        with patch.object(context, "_local_encoder", return_value=None):
            chunks = TokenChunker(TokenChunkerConfig(chunk_token_size=6, table_context_size=3)).chunk(
                "json", "", from_upstream=source,
            )
        self.assertEqual([chunk["text"] for chunk in chunks], ["abcdef", "ghijkl", "jklamount012", "012345", "6789"])
        self.assertEqual(chunks[2]["position_int"], [3, 7])
        self.assertEqual(source, original)

    def test_child_splits_keep_separators_without_copying_the_entire_parent(self):
        config = TokenChunkerConfig(children_delimiters=["(。|！)"])
        result = TokenChunker(config).chunk("json", "", [{"text": "费用。时间！结论"}])
        self.assertEqual([chunk["text"] for chunk in result], ["费用。", "时间！", "结论"])

    def test_multiple_child_patterns_keep_source_text_and_location(self):
        config = TokenChunkerConfig(children_delimiters=["(。|！)", "；", "(?=^开头)"])
        source = [{"text": "开头。时间！费用；结论", "position_int": [7, 4]}]
        chunks = TokenChunker(config).chunk("json", "", source)
        self.assertEqual([chunk["text"] for chunk in chunks], ["开头。", "时间！", "费用；", "结论"])
        self.assertTrue(all(chunk["position_int"] == [7, 4] for chunk in chunks))
        self.assertEqual("".join(chunk["text"] for chunk in chunks), source[0]["text"])
