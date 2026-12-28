import unittest
from types import SimpleNamespace
from unittest.mock import patch

from autogen_agentchat.messages import MultiModalMessage
from autogen_core import Image
from fastapi import HTTPException
from PIL import Image as PILImage

from app.services.models.input_policy import image_for_model, image_transport_limits, validate_images, validate_model_messages
from app.services.discussion.runtime_config import ModelSnapshot


class ModelInputPolicyTests(unittest.TestCase):
    def model(self, endpoint='https://api.anthropic.com/v1', accepts_image=True):
        return SimpleNamespace(name='chosen-model', api_base=endpoint, accepts_image=accepts_image)

    def test_checks_encoded_not_original_size_and_full_request(self):
        image = Image.from_pil(PILImage.new('RGB', (1, 1)))
        with patch.object(Image, 'to_base64', return_value='A' * 10_000_004):
            with self.assertRaises(HTTPException) as error:
                validate_images([image], [self.model()])
            self.assertIn('编码', error.exception.detail)
        with patch.object(Image, 'to_base64', return_value='A' * 9_000_000):
            with self.assertRaises(HTTPException) as error:
                validate_images([image] * 3, [self.model()], text_bytes=2_000_000)
            self.assertIn('请求体', error.exception.detail)

    def test_unknown_gateways_do_not_inherit_official_hostname_limits(self):
        official = image_transport_limits(self.model('https://api.deepseek.com'))
        gateway = image_transport_limits(self.model('https://api.deepseek.com.gateway.test/v1'))
        self.assertTrue(official['verified_endpoint'])
        self.assertFalse(gateway['verified_endpoint'])
        self.assertLess(gateway['request_bytes'], official['request_bytes'])

    def test_history_images_and_mixed_participants_cannot_bypass_capability(self):
        image = Image.from_pil(PILImage.new('RGB', (1, 1)))
        with self.assertRaises(HTTPException):
            validate_images([image], [self.model(), self.model(accepts_image=False)])
        with self.assertRaises(HTTPException):
            validate_model_messages(self.model(accepts_image=False), [MultiModalMessage(content=['history', image], source='user')])

    def test_runtime_snapshot_keeps_image_flag_immutable(self):
        model = SimpleNamespace(id='m', name='model', model_name='model', context_window=65536,
                                modality='text', enabled=True, is_chief_judge=False, provider=None,
                                api_base='https://example.test/v1', api_key='test', accepts_image=True)
        snapshot = ModelSnapshot.capture(model)
        model.accepts_image = False
        self.assertTrue(snapshot.accepts_image)
        self.assertTrue(snapshot.audit()['accepts_image'])

    def test_minimax_uses_its_supported_detail_value_after_message_validation(self):
        image = image_for_model(PILImage.new('RGB', (32, 32)), self.model('https://api.minimax.cn/v1'))
        message = MultiModalMessage(content=['describe', image], source='user')
        self.assertEqual(message.content[1].to_openai_format()['image_url']['detail'], 'default')
        image = image_for_model(PILImage.new('RGB', (32, 32)), self.model())
        self.assertEqual(image.to_openai_format()['image_url']['detail'], 'auto')
