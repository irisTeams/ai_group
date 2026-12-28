import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from PIL import Image as PILImage
from autogen_core import Image
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.core.database import Base, get_db
from app.main import create_app
from app.models.attachments import ChatAttachment
from app.models.research import ResearchRun
from app.services.attachments.policy import MAX_TOTAL_BYTES
from app.models.orm import ModelConfig, ModelProvider, Session, SessionMessage
from app.services.discussion.stream_hub import StreamHub
from tests.pdf_fixture import make_pdf, text_at


class AttachmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.engine = create_async_engine('sqlite+aiosqlite:///' + Path(self.folder.name, 'files.db').as_posix())
        @event.listens_for(self.engine.sync_engine, 'connect')
        def fk(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with self.factory() as db:
            db.add(ModelProvider(id='provider', name='Mock', api_base='http://127.0.0.1:1/v1'))
            await db.flush()
            db.add(ModelConfig(id='model', name='Mock', model_name='mock', provider_id='provider', api_key='fake', context_window=65536, accepts_image=True))
            db.add_all([Session(id='session', model_ids=['model']), Session(id='other', model_ids=['model'])])
            await db.commit()
        self.enterContext(patch('app.core.database.AsyncSessionLocal', self.factory))
        self.enterContext(patch('app.services.projects.memory_candidates.create_model_client',
                                side_effect=lambda _: ReplayChatCompletionClient(['{"memories":[]}'])))
        self.enterContext(patch('app.services.sessions.titles.create_model_client', side_effect=lambda _: ReplayChatCompletionClient(['附件讨论'])))
        self.captured = []
        captured = self.captured
        class Model(ReplayChatCompletionClient):
            def __init__(self, _):
                super().__init__(['已阅读附件。'] * 12, model_info={'vision': True, 'function_calling': False, 'json_output': False, 'family': 'unknown', 'structured_output': False})
            async def create_stream(self, messages, **kwargs):
                captured.append(messages)
                async for value in super().create_stream(messages, **kwargs):
                    yield value
        self.enterContext(patch('app.routers.single_chat.create_model_client', Model))
        self.enterContext(patch('app.services.discussion.debate_service.create_model_client', Model))
        app = create_app()
        async def database():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except BaseException:
                    await db.rollback()
                    raise
        app.dependency_overrides[get_db] = database
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test')

    async def asyncTearDown(self):
        from app.services.sessions.titles import SessionTitleTasks
        await SessionTitleTasks.shutdown()
        StreamHub.remove_session('session')
        StreamHub.remove_session('other')
        await self.client.aclose()
        await self.engine.dispose()
        self.folder.cleanup()

    async def upload(self, name='notes.txt', data=b'Unique project constraint: 4173 yuan.'):
        response = await self.client.post('/api/attachments', files={'file': (name, data)})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    async def test_document_enters_model_input_persists_and_cannot_be_rebound(self):
        item = await self.upload()
        payload = {'session_id': 'session', 'model_id': 'model', 'message': 'Analyze', 'attachment_ids': [item['id']], 'request_id': '0dd61bf0-5963-44e1-a381-c655b467274d'}
        result = await self.client.post('/api/chat/send', json=payload)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertIn('4173 yuan', str(self.captured[0]))
        repeated = await self.client.post('/api/chat/send', json=payload)
        self.assertEqual(repeated.json()['run_id'], result.json()['run_id'])
        self.assertEqual(len(self.captured), 1)
        session = (await self.client.get('/api/sessions/session')).json()
        self.assertEqual(session['messages'][0]['metadata']['attachments'][0]['name'], 'notes.txt')
        preview = (await self.client.get('/api/attachments/' + item['id'])).json()
        self.assertIn('4173 yuan', preview['text'])
        self.assertEqual((await self.client.delete('/api/attachments/' + item['id'])).status_code, 409)
        duplicate = await self.client.post('/api/chat/send', json={'session_id': 'other', 'model_id': 'model', 'message': 'Analyze', 'attachment_ids': [item['id']]})
        self.assertEqual(duplicate.status_code, 409)
        await self.client.post('/api/chat/send', json={'session_id': 'session', 'model_id': 'model', 'message': 'What was the constraint?'})
        self.assertIn('4173 yuan', str(self.captured[-1]))
        await self.client.delete('/api/sessions/session')
        self.assertEqual((await self.client.get('/api/attachments/' + item['id'])).status_code, 404)

    async def test_image_is_validated_and_sent_as_image_in_discussion(self):
        image = io.BytesIO()
        PILImage.new('RGB', (64, 40), '#678').save(image, format='PNG')
        item = await self.upload('image.png', image.getvalue())
        content = await self.client.get('/api/attachments/' + item['id'] + '/content')
        self.assertEqual(content.headers['content-type'], 'image/jpeg')
        result = await self.client.post('/api/discussion/start', json={'session_id': 'session', 'question': 'Describe the image', 'attachment_ids': [item['id']]})
        self.assertEqual(result.status_code, 202, result.text)
        self.assertTrue(self.captured)
        self.assertTrue(any(isinstance(part, Image) for messages in self.captured for msg in messages if isinstance(msg.content, list) for part in msg.content))
        async with self.factory() as db:
            run = await db.get(ResearchRun, result.json()['run_id'])
            self.assertEqual(run.status, 'done')

    async def test_validation_and_removal(self):
        for name, content, status in [('bad.png', b'not image', 422), ('code.exe', b'MZ', 400), ('empty.txt', b'', 400), ('large.txt', b'x' * (20 * 1024 * 1024 + 1), 413)]:
            response = await self.client.post('/api/attachments', files={'file': (name, content)})
            self.assertEqual(response.status_code, status, response.text[:200])
        item = await self.upload()
        self.assertEqual((await self.client.delete('/api/attachments/' + item['id'])).status_code, 204)
        self.assertEqual((await self.client.get('/api/attachments/' + item['id'])).status_code, 404)
        result = await self.client.post('/api/chat/send', json={'session_id': 'session', 'model_id': 'model', 'message': 'test', 'attachment_ids': ['missing']})
        self.assertEqual(result.status_code, 404)
        async with self.factory() as db:
            self.assertIsNone(await db.scalar(select(SessionMessage)))

    async def test_text_models_reject_images_before_acceptance_but_read_documents(self):
        image = io.BytesIO()
        PILImage.new('RGB', (32, 32), 'red').save(image, format='PNG')
        item = await self.upload('image.png', image.getvalue())
        async with self.factory() as db:
            model = await db.get(ModelConfig, 'model')
            model.accepts_image = False
            await db.commit()
        for endpoint, body in [('/api/chat/send', {'model_id': 'model', 'message': 'read'}),
                               ('/api/discussion/start', {'question': 'read'})]:
            result = await self.client.post(endpoint, json={**body, 'session_id': 'session', 'attachment_ids': [item['id']]})
            self.assertEqual(result.status_code, 400, result.text)
            self.assertIn('Mock', result.json()['detail'])
        self.assertEqual(self.captured, [])
        async with self.factory() as db:
            self.assertIsNone((await db.get(ChatAttachment, item['id'])).message_id)
            self.assertIsNone(await db.scalar(select(SessionMessage)))
        document = await self.upload()
        result = await self.client.post('/api/chat/send', json={'model_id': 'model', 'session_id': 'session', 'message': 'read', 'attachment_ids': [document['id']]})
        self.assertEqual(result.status_code, 202, result.text)
        self.assertIn('4173 yuan', str(self.captured[0]))

    async def test_formats_match_capabilities_and_animated_images_are_explicitly_rejected(self):
        policy = (await self.client.get('/api/attachments/capabilities')).json()
        self.assertIn('.csv', policy['extensions'])
        self.assertIn('.xlsx', policy['extensions'])
        self.assertIsNone(policy['max_text_tokens'])
        self.assertTrue(all(group['max_bytes'] == 20 * 1024 * 1024 for group in policy['groups']))
        item = await self.upload('costs.csv', 'item,cost\ncourse,4173'.encode())
        preview = (await self.client.get('/api/attachments/' + item['id'])).json()
        self.assertIn('course | 4173', preview['text'])
        self.assertGreater(item['estimated_tokens'], 0)
        response = await self.client.post('/api/attachments', files={'file': ('costs.xlsx', b'unsupported')})
        self.assertEqual(response.status_code, 422)
        gif = io.BytesIO()
        PILImage.new('RGB', (20, 20), 'red').save(gif, format='GIF', save_all=True,
            append_images=[PILImage.new('RGB', (20, 20), 'blue')], duration=100)
        response = await self.client.post('/api/attachments', files={'file': ('animated.gif', gif.getvalue())})
        self.assertEqual(response.status_code, 422)
        self.assertIn('动画', response.json()['detail'])

    async def test_long_document_retrieves_tail_with_small_model_context(self):
        item = await self.upload(data=('reading constraint\n' * 6000 + '\nThe ZebraPin is 879421.').encode())
        async with self.factory() as db:
            model = await db.get(ModelConfig, 'model')
            model.context_window = 4096
            await db.commit()
        payload = {'session_id': 'session', 'model_id': 'model', 'message': 'What is ZebraPin?', 'attachment_ids': [item['id']]}
        result = await self.client.post('/api/chat/send', json=payload)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertTrue(self.captured)
        self.assertIn('879421', str(self.captured[0]))
        session = (await self.client.get('/api/sessions/session')).json()
        answer = next(message for message in session['messages'] if message['type'] == 'ai')
        self.assertEqual(answer['metadata']['context']['attachments'][0]['mode'], 'retrieval')

    async def test_aggregate_size_checked_before_acceptance(self):
        item = await self.upload()
        async with self.factory() as db:
            attachment = await db.get(ChatAttachment, item['id'])
            attachment.size = MAX_TOTAL_BYTES + 1
            await db.commit()
        payload = {'session_id': 'session', 'model_id': 'model', 'message': 'Read', 'attachment_ids': [item['id']]}
        result = await self.client.post('/api/chat/send', json=payload)
        self.assertEqual(result.status_code, 413)
        self.assertIn('20 MB', result.json()['detail'])
        self.assertEqual(self.captured, [])

    async def test_dense_documents_and_long_pdfs_are_retained_with_paginated_preview(self):
        result = await self.client.post('/api/attachments', files={'file': ('long.txt', ('重要约束 ' * 5000).encode())})
        self.assertEqual(result.status_code, 201, result.text)
        self.assertGreater(result.json()['estimated_tokens'], 12000)
        url = '/api/attachments/' + result.json()['id']
        preview = (await self.client.get(url, params={'limit': 1000})).json()
        self.assertEqual(len(preview['text']), 1000)
        self.assertEqual(preview['next_offset'], 1000)
        following = (await self.client.get(url, params={'offset': 1000, 'limit': 1000})).json()
        self.assertEqual(following['next_offset'], 2000)
        pdf = make_pdf(text_at(f'Page evidence {number + 1}') for number in range(101))
        result = await self.client.post('/api/attachments', files={'file': ('long.pdf', pdf)})
        self.assertEqual(result.status_code, 201, result.text)
        preview = (await self.client.get('/api/attachments/' + result.json()['id'])).json()
        self.assertIn('Page evidence 101', preview['text'])
