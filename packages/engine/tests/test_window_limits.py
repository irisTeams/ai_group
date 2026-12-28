"""Context-window selection, validation and final dispatch without provider calls."""
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from pydantic import ValidationError

from app.models.model_config import ModelConfigCreate, ModelConfigUpdate
from app.routers.model_configs import api_update_model_config
from app.services.discussion.budget import MeteredClient
from app.services.discussion.context import catalog_window, count_tokens, effective_window, get_context_window
from app.services.discussion.errors import describe_error
from app.services.discussion.input_context import ContextLimitError


class ModelWindowTests(unittest.IsolatedAsyncioTestCase):
    def test_catalog_prefers_smallest_deployment_limit_and_ignores_output_limits(self):
        self.assertEqual(catalog_window({"context_length": 130000, "top_provider": {
            "context_length": "65536", "max_completion_tokens": 4096}}), 65536)
        self.assertEqual(catalog_window({"context_window": None, "limits": {"max_input_tokens": 8192}}), 8192)
        self.assertEqual(catalog_window({"max_position_embeddings": 32768}), 32768)
        self.assertIsNone(catalog_window({"context_length": True, "max_tokens": 2048, "max_output_tokens": 2048}))
        for invalid in [None, 0, -1, "8K", float("inf"), 10000001, [], {}, "2" * 50000]:
            self.assertIsNone(catalog_window({"context_window": invalid}))
        self.assertEqual(get_context_window("vendor/GPT-5.4-nano"), get_context_window("gpt-5.4-nano"))
        self.assertEqual(effective_window("gpt-5.4-nano", 4608), 4608)
        self.assertEqual(effective_window("private", None, "Ollama"), 8192)
        self.assertEqual(effective_window("private", None), 32768)

    def test_reject_impossible_values_on_direct_create_and_update(self):
        for invalid in [0, -2048, 1023, 10000001, 4096.8, True]:
            with self.assertRaises(ValidationError):
                ModelConfigUpdate(context_window=invalid)
            with self.assertRaises(ValidationError):
                ModelConfigCreate(name="Test", provider_id="local", context_window=invalid)

    async def test_setting_omitted_does_not_overwrite_a_custom_deployment_limit(self):
        model = SimpleNamespace(id="model", name="My Model", model_name="some-model",
                                api_base="", api_key="", provider_id="local", context_window=65536,
                                provider=SimpleNamespace(name="Ollama", api_base="http://localhost:11434/v1"))
        with patch.multiple("app.routers.model_configs", get_model_config=AsyncMock(return_value=model),
                            update_model_config=(update := AsyncMock(return_value=model))):
            await api_update_model_config("model", ModelConfigUpdate(name="New name"), Mock())
            self.assertNotIn("context_window", update.await_args.args[2])
            await api_update_model_config("model", ModelConfigUpdate(context_window=None), Mock())
            self.assertEqual(update.await_args.args[2]["context_window"], 8192)
            await api_update_model_config("model", ModelConfigUpdate(model_name="new", context_window=128000), Mock())
            self.assertEqual(update.await_args.args[2]["context_window"], 128000)

    async def test_final_guard_includes_sdk_messages_and_reduces_output_before_reservation(self):
        ledger = SimpleNamespace(allowance=AsyncMock(return_value=None), output_limit=Mock(return_value=1024),
                                 reserve=AsyncMock(side_effect=lambda *a, **kw: ("call", kw["output_limit"])),
                                 record_input_block=AsyncMock())
        client = MeteredClient(SimpleNamespace(), ledger, "m", "chat", 2048)
        message = SimpleNamespace(content="word " * (1050 if count_tokens("word " * 1050) < 2048 else 210))
        self.assertGreaterEqual(count_tokens(message.content), 1050)
        _, options = await client._reserve([message], {})
        reservation = ledger.reserve.await_args.kwargs
        self.assertLess(options["extra_create_args"]["max_tokens"], 1024)
        self.assertEqual(reservation["input_estimate"] + reservation["output_limit"], 2048)
        large = SimpleNamespace(content="多字节😅" * 2048)
        with self.assertRaises(ContextLimitError):
            await client._reserve([message, large], {})
        ledger.reserve.assert_awaited_once()
        ledger.record_input_block.assert_awaited_once()

    def test_provider_rejection_is_actionable_without_echoing_private_content(self):
        exception = Exception("sensitive question")
        exception.status_code = 400
        exception.body = {"code": "context_length_exceeded", "message": "secret included"}
        failure = describe_error(exception)
        self.assertEqual(failure.code, "context_limit")
        self.assertNotIn("secret", failure.message)
        self.assertNotIn("sensitive", failure.message)
        self.assertGreater(count_tokens("1️⃣中文和🚀"), 0)
