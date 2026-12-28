"""Six simulated models, PDFs, real local KB retrieval, web evidence and all discussion stages."""
import asyncio
import json
import re
import unittest
from unittest.mock import patch

from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select

from app.models.attachments import ChatAttachment
from app.models.memory import Project, ProjectSession
from app.models.orm import ModelConfig, Session, SessionMessage, KnowledgeBase, Document, Chunk
from app.models.research import ResearchRun, RunEvent
from app.models.run_budget import RunUsage
from app.models.web_search import WebResult
from app.repositories.research import session_research
from app.services.web_search.research import IndependentResearch
from tests import test_runs as fixtures
from test_attachment_reading import reply
from test_efficient_attachment_reading import pdf_fixture


class EfficientDiscussionTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown
    start = fixtures.RunReliabilityTests.start

    async def test_six_participants_two_documents_kb_search_review_response_and_restart(self):
        ids = ['one', 'two', 'three', 'four', 'five', 'six']
        async with self.factory() as db:
            for mid in ids:
                current = await db.get(ModelConfig, mid)
                if not current:
                    current = ModelConfig(id=mid, name=mid, model_name=mid, provider_id='provider', api_key='fixture')
                    db.add(current)
                current.context_window, current.accepts_image = 131072, True
            (await db.get(Session, 'session')).model_ids = ids
            db.add(KnowledgeBase(id='kb', name='Synthetic requirements'))
            db.add(Project(id='project', name='Synthetic project', knowledge_base_ids=['kb']))
            await db.flush()
            db.add(ProjectSession(session_id='session', project_id='project', use_memory=False))
            db.add(Document(id='doc', kb_id='kb', filename='constraints.txt', status='已索引', chunk_count=1))
            await db.flush()
            db.add(Chunk(id='chunk', kb_id='kb', doc_id='doc', content_with_weight='Product constraint: mandatory offline recovery, KB PIN 4173.',
                         available_int=True, position_info={'page': 1}))
            for mid, pages, visual in [('plan', 49, (2,)), ('framework', 23, (2,))]:
                data = pdf_fixture(pages, visual)
                db.add(ChatAttachment(id=mid, filename=mid + '.pdf', kind='document', mime_type='application/pdf', size=len(data),
                                      data=data, text='Old extraction with decorative borders labelled as figures.'))
            await db.commit()
        captured, reads, searches = [], [], []
        active, maximum, entered = {}, {}, {}
        gates = {phase: asyncio.Event() for phase in ('review', 'response')}

        class Client(ReplayChatCompletionClient):
            def __init__(self, model):
                super().__init__(['unused'] * 10, model_info={'vision': True, 'function_calling': False,
                    'json_output': False, 'family': 'unknown', 'structured_output': False})
                self.mid = model.id

            async def create(self, messages, **kwargs):
                if '检索计划' in messages[0].content:
                    return reply(json.dumps({'queries': [f'{self.mid} official requirements']}))
                reads.append(str(messages[-1].content))
                return reply('Figure evidence: A depends on B; verify the original page.')

            async def create_stream(self, messages, **kwargs):
                system = messages[0].content
                content = '\n'.join(message.content for message in messages if isinstance(message.content, str))
                citations = re.findall(r'"id": "([DW][a-f0-9]{12})"', content)
                source = next((value for value in citations if value.startswith('D')), '')
                citation = f' [{source}]' if source else ''
                prefix = f'P{ids.index(self.mid) + 1}'
                if '唯一一次作者回应' in system:
                    phase, answer = 'response', f'[回应 {prefix}-C1|修订] 明确离线恢复条件。' + citation
                elif '「提案层」' in system:
                    phase, answer = 'proposal', f'[{prefix}-C1|事实] 资料要求支持离线恢复。' + citation
                elif '「辩论层」' in system:
                    target = f'P{(ids.index(self.mid) + 1) % len(ids) + 1}-C1'
                    phase, answer = 'review', f'[质疑 {target}] 恢复机制如何验证？' + citation
                else:
                    phase, answer = 'aggregation', '结论：技术路线需验证恢复机制，保留证据缺口。' + citation
                captured.append({'model': self.mid, 'phase': phase, 'content': content})
                active[phase] = active.get(phase, 0) + 1
                maximum[phase] = max(maximum.get(phase, 0), active[phase])
                try:
                    if phase in gates:
                        entered[phase] = entered.get(phase, 0) + 1
                        if entered[phase] == 3:
                            gates[phase].set()
                        await asyncio.wait_for(gates[phase].wait(), 8)
                    yield answer
                    yield reply(answer)
                finally:
                    active[phase] -= 1

        async def search(connection, query):
            searches.append(query)
            return [WebResult(title='Synthetic reference', url='https://example.com/reference', excerpt='Documented recovery behaviour.')]

        with patch('app.services.discussion.debate_service.create_model_client', side_effect=Client), \
             patch('app.services.discussion.debate_service.IndependentResearch', side_effect=lambda factory: IndependentResearch(factory, search)):
            receipt, tasks = await self.start(mode='discussion', question='Analyze all product constraints and requirements.',
                attachment_ids=['plan', 'framework'], model_ids=ids, web_search=True, max_response_models=6)
            await tasks()
        async with self.factory() as db:
            run = await db.get(ResearchRun, receipt['run_id'])
            self.assertEqual(run.status, 'done', run.error)
            self.assertEqual(run.options['review_schedule'], 'cross-review-v1')
            messages = list((await db.scalars(select(SessionMessage).where(SessionMessage.type == 'ai'))).all())
            self.assertEqual(len(messages), 19)
            self.assertTrue(all(message.metadata_['status'] == 'complete' for message in messages))
            self.assertTrue(all(message.metadata_.get('citation_ids') for message in messages))
            usage = list((await db.scalars(select(RunUsage).where(RunUsage.run_id == run.id))).all())
            self.assertFalse(any(row.status in ('failed', 'blocked', 'running') for row in usage))
            file_usage = [row for row in usage if row.phase == 'file_reading']
            self.assertEqual(len(file_usage), 2)
            events = list((await db.scalars(select(RunEvent).where(RunEvent.run_id == run.id).order_by(RunEvent.sequence))).all())
            progress = [event.payload['progress'] for event in events if event.payload['type'] == 'file_progress']
            self.assertTrue(progress)
            self.assertEqual(sorted(set(p['revision'] for p in progress)), [p['revision'] for p in progress])
            self.assertTrue(all(doc['status'] == 'complete' for doc in run.stats['reading']['documents']))
            self.assertFalse((await db.get(Session, 'session')).is_discussing)
        self.assertEqual(len(reads), 2)
        self.assertEqual({key: maximum[key] for key in gates}, {'review': 3, 'response': 3})
        self.assertEqual(len(searches), 6)
        self.assertEqual([sum(c['phase'] == phase for c in captured) for phase in ('proposal', 'review', 'response', 'aggregation')], [6, 6, 6, 1])
        for call in captured:
            if call['phase'] == 'review':
                self.assertNotIn('已有审阅 ', call['content'])
            self.assertIn('KB PIN 4173', call['content'])
            self.assertIn('Page 49:', call['content'])
            self.assertIn('Page 23:', call['content'])
        await self.engine.dispose()
        async with self.factory() as db:
            snapshot = await session_research(db, 'session')
            saved = snapshot['runs'][0]
            self.assertEqual(saved['status'], 'done')
            self.assertEqual(len(saved['stats']['reading']['documents']), 2)
            self.assertTrue(any(source['kind'] == 'document' for source in snapshot['sources']))
