"""Exercise actual AutoGen responses, partial failures and downstream context."""
import asyncio
import json
import unittest
from unittest.mock import patch

import httpx
from autogen_core.models import CreateResult, RequestUsage, UserMessage
from autogen_ext.models.openai import OpenAIChatCompletionClient
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select

from app.models.orm import SessionMessage
from app.models.research import ResearchRun, RunEvent
from app.services.discussion.answer_stream import AnswerStream
from app.services.discussion.chat_runtime import ChatRuntime
from app.services.discussion.debate_service import DiscussionService
from tests import test_runs as fixtures


class AnswerStreamTests(unittest.TestCase):
    def test_split_markers_unicode_and_bounded_thought_buffer(self):
        for size in (1, 2, 7, 20, 1000):
            stream = AnswerStream()
            text = '  <think>思考🙂' + '内容' * 3000 + '</think>正文🙂\n```html\n<think>literal</think>\n```'
            parts = [stream.feed(text[offset:offset + size]) for offset in range(0, len(text), size)]
            self.assertEqual(''.join(parts), '正文🙂\n```html\n<think>literal</think>\n```')
        stream = AnswerStream()
        self.assertEqual(stream.feed('<think>' + '内容' * 100000), '')
        self.assertLess(len(stream._pending), len('</think>'))
        self.assertEqual(stream.feed('still no answer'), '')

    def test_ordinary_markdown_comparisons_and_tags_inside_body_are_preserved(self):
        for text in ('普通回答🙂', '<table>合法正文</table>', '1 < 2', '```xml\n<think>示例</think>\n```', '说明 <think>literal</think>'):
            stream = AnswerStream()
            self.assertEqual(''.join(stream.feed(char) for char in text), text)


class AnswerPersistenceTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown
    start = fixtures.RunReliabilityTests.start

    async def exercise(self, mode, ending='complete'):
        receipt, tasks = await self.start(mode=mode)
        inputs = []
        class Client(ReplayChatCompletionClient):
            def __init__(self, model):
                super().__init__(['unused'])

            async def create_stream(self, messages, **kwargs):
                inputs.append(json.dumps([item.model_dump(mode='json') for item in messages], ensure_ascii=False))
                for part in ('<thi', 'nk>THOUGHT-SHOULD-NOT-LEAK', '</thi', 'nk>'):
                    yield part
                if ending == 'empty':
                    yield CreateResult(content='', thought='THOUGHT-SHOULD-NOT-LEAK', finish_reason='stop',
                                       usage=RequestUsage(prompt_tokens=100, completion_tokens=100), cached=False)
                    return
                yield '可见的部分回答'
                if ending == 'failure':
                    raise RuntimeError('fixture transport failed')
                if ending == 'cancel':
                    if mode == 'single':
                        ChatRuntime.cancel('session', receipt['run_id'])
                    else:
                        DiscussionService.cancel_session('session', receipt['run_id'])
                    raise asyncio.CancelledError()
                # Deliberately differs from deltas: the final response wins.
                yield CreateResult(content='最终正文\n```html\n<think>保留代码示例</think>\n```',
                                   thought='THOUGHT-SHOULD-NOT-LEAK',
                                   finish_reason=ending if ending in ('length', 'content_filter') else 'stop',
                                   usage=RequestUsage(prompt_tokens=100, completion_tokens=100), cached=False)

        with patch('app.routers.single_chat.create_model_client', side_effect=Client), \
             patch('app.services.discussion.debate_service.create_model_client', side_effect=Client):
            await tasks()
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt['run_id'])
            messages = list((await db.scalars(select(SessionMessage).where(SessionMessage.type == 'ai',
                             SessionMessage.metadata_['run_id'].as_string() == run.id))).all())
            events = list((await db.scalars(select(RunEvent).where(RunEvent.run_id == run.id))).all())
        self.assertNotIn('THOUGHT-SHOULD-NOT-LEAK', '\n'.join(inputs))
        self.assertNotIn('THOUGHT-SHOULD-NOT-LEAK', json.dumps([event.payload for event in events], ensure_ascii=False))
        self.assertTrue(messages)
        for message in messages:
            self.assertNotIn('THOUGHT-SHOULD-NOT-LEAK', message.content)
        return run, messages, inputs

    async def test_single_and_discussion_save_final_body_and_pass_only_body_to_peers(self):
        for mode in ('single', 'discussion'):
            with self.subTest(mode=mode):
                run, messages, inputs = await self.exercise(mode)
                self.assertEqual(run.status, 'done')
                self.assertTrue(all(message.content == '最终正文\n```html\n<think>保留代码示例</think>\n```' for message in messages))
                if mode == 'discussion':
                    self.assertIn('最终正文', inputs[-1])
                    self.assertNotIn('可见的部分回答', inputs[-1])

    async def test_partial_answer_survives_failure_and_cancellation_without_thoughts(self):
        for ending in ('failure', 'cancel'):
            for mode in ('single', 'discussion'):
                with self.subTest(mode=mode, ending=ending):
                    run, messages, _ = await self.exercise(mode, ending)
                    self.assertEqual(run.status, 'cancelled' if ending == 'cancel' else 'failed')
                    self.assertTrue(any(message.content == '可见的部分回答' for message in messages))
                    self.assertTrue(all(message.content in ('可见的部分回答', '') for message in messages))

    async def test_thought_only_response_is_not_a_successful_answer(self):
        for mode in ('single', 'discussion'):
            with self.subTest(mode=mode):
                run, messages, _ = await self.exercise(mode, 'empty')
                self.assertEqual(run.status, 'failed')
                self.assertTrue(all(message.metadata_['status'] == 'failed' for message in messages))

    async def test_provider_stopped_answers_keep_canonical_body_without_success(self):
        for ending in ('content_filter', 'length'):
            for mode in ('single', 'discussion'):
                with self.subTest(mode=mode, ending=ending):
                    run, messages, inputs = await self.exercise(mode, ending)
                    self.assertEqual(run.status, 'failed')
                    self.assertEqual(len(inputs), 1 if mode == 'single' else 2)
                    for message in messages:
                        self.assertEqual(message.metadata_['status'], 'failed')
                        self.assertEqual(message.metadata_['finish_reason'], ending)
                        self.assertEqual(message.content, '最终正文\n```html\n<think>保留代码示例</think>\n```')
                    async with self.factory() as db:
                        from app.models.run_budget import RunUsage
                        calls = list((await db.scalars(select(RunUsage).where(RunUsage.run_id == run.id,
                            RunUsage.phase.in_(('chat', 'proposal'))))).all())
                        self.assertEqual(len(calls), len(inputs))
                        self.assertTrue(all(row.status == 'failed' and row.input_tokens == 100
                                            and row.output_tokens == 100 and row.reason for row in calls))


class OpenAIReasoningContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_installed_sdk_emits_thought_markers_but_final_content_is_separate(self):
        def handler(request):
            payload = json.loads(request.content)
            self.assertTrue(payload['stream'])
            records = []
            for delta, finish in (({'reasoning_content': 'SDK-THOUGHT'}, None),
                                  ({'reasoning_content': ''}, None),
                                  ({'content': '实际正文🙂'}, None), ({}, 'stop')):
                records.append({'id': 'fixture', 'object': 'chat.completion.chunk', 'created': 0, 'model': 'fixture',
                                'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]})
            records.append({'id': 'fixture', 'object': 'chat.completion.chunk', 'created': 0, 'model': 'fixture',
                            'choices': [], 'usage': {'prompt_tokens': 10, 'completion_tokens': 20, 'total_tokens': 30}})
            wire = ''.join('data: ' + json.dumps(record, ensure_ascii=False) + '\n\n' for record in records) + 'data: [DONE]\n\n'
            return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, content=wire.encode())
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = OpenAIChatCompletionClient(model='fixture', api_key='fixture', base_url='https://example.invalid/v1',
            http_client=http_client, model_info={'vision': False, 'function_calling': False, 'json_output': False,
                                               'family': 'custom', 'structured_output': False})
        raw, body, final = '', '', None
        stream = AnswerStream()
        try:
            async for item in client.create_stream([UserMessage(content='构造问题', source='user')]):
                if isinstance(item, str):
                    raw += item
                    body += stream.feed(item)
                else:
                    final = item
        finally:
            await client.close()
        self.assertIn('<think>SDK-THOUGHT</think>', raw)
        self.assertEqual(body, '实际正文🙂')
        self.assertEqual(final.content, body)
        self.assertIn('SDK-THOUGHT', final.thought)
