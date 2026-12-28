"""Last-turn replacement with real persistence and simulated providers only."""
import unittest
from uuid import uuid4
from unittest.mock import patch
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import event, select, func
from autogen_ext.models.replay import ReplayChatCompletionClient

from app.models.orm import ModelConfig, Session, SessionMessage
from app.models.research import ResearchRun
from app.models.attachments import ChatAttachment, AttachmentReadCache
from app.models.memory import MemoryItem, RecordVersion, Project, ProjectSession
from app.repositories.sessions import list_messages
from app.repositories.research import session_research
from app.services.projects.context import recall_project_history
from app.routers.message_edits import EditMessageRequest, edit_and_resend
from tests import test_runs as fixtures


class MessageEditTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown
    start = fixtures.RunReliabilityTests.start
    finish = fixtures.RunReliabilityTests.finish

    async def edit(self, message_id, content='Updated requirement', key=None, session='session'):
        tasks = BackgroundTasks()
        async with self.factory() as db:
            try:
                result = await edit_and_resend(session, message_id, EditMessageRequest(
                    content=content, request_id=key or uuid4()), tasks, db)
                await db.commit()
                return result, tasks
            except BaseException:
                await db.rollback()
                raise

    async def old_turn(self, **kwargs):
        receipt, _ = await self.start(question='OBSOLETE_CONSTRAINT_20', **kwargs)
        await self.finish(receipt['run_id'])
        async with self.factory() as db:
            db.add(SessionMessage(session_id='session', type='ai', model_id='one', phase='chat',
                round=receipt['round'], content='OBSOLETE_ANSWER', metadata_={'run_id': receipt['run_id'], 'status': 'complete'}))
            await db.commit()
        return receipt

    async def test_send_and_resend_lock_once_and_read_the_source_once(self):
        locks, originals = [], []

        def record(conn, statement, multiparams, params, options):
            if not statement.is_select:
                return
            selected = [column['expr'] for column in statement.column_descriptions]
            if any(expr is Session for expr in selected) and statement._for_update_arg is not None:
                locks.append(statement)
            if any(expr is ResearchRun for expr in selected):
                originals.append(statement)

        engine = self.engine.sync_engine
        event.listen(engine, 'before_execute', record)
        self.addCleanup(event.remove, engine, 'before_execute', record)
        for mode in ('single', 'discussion'):
            with self.subTest(mode=mode):
                locks.clear()
                first, _ = await self.start(mode=mode, question='旧条件  100 元。')
                self.assertEqual(len(locks), 1)
                await self.finish(first['run_id'])
                locks.clear()
                originals.clear()
                content = '上限  230 元。\n单独核对材料费，保留 💡。'
                new, tasks = await self.edit(first['user_msg']['id'], content=content)
                self.assertEqual((len(locks), len(originals)), (1, 1))
                self.assertNotIn('context_snapshot', str(originals[0]))
                self.assertEqual(new['user_msg']['content'], content)
                self.assertEqual(len(tasks.tasks), 1)
                await self.finish(new['run_id'])
                async with self.factory() as db:
                    original = await db.get(SessionMessage, first['user_msg']['id'])
                    self.assertEqual(original.content, '旧条件  100 元。')
                    self.assertTrue(original.metadata_['superseded'])
                    self.assertEqual((await db.get(ResearchRun, new['run_id'])).question, content)

    async def test_direct_replacement_requires_the_original_attachments_and_replays_the_receipt(self):
        async with self.factory() as db:
            for key in ('used', 'other'):
                db.add(ChatAttachment(id=key, filename='file.txt', kind='document', mime_type='text/plain',
                                      size=4, data=b'text', text='text'))
            await db.commit()
        old = await self.old_turn(attachment_ids=['used'])
        source_id = old['user_msg']['id']
        for attachments in ([], ['other']):
            with self.assertRaises(HTTPException) as caught:
                await self.start(replace_message_id=source_id, attachment_ids=attachments)
            self.assertEqual(caught.exception.status_code, 409)
        key = uuid4()
        new, _ = await self.start(key, replace_message_id=source_id, attachment_ids=['used'])
        repeated, tasks = await self.start(key, replace_message_id=source_id, attachment_ids=['used'])
        self.assertEqual(new, repeated)
        self.assertEqual(tasks.tasks, [])
        async with self.factory() as db:
            self.assertEqual((await db.get(ChatAttachment, 'used')).message_id, new['user_msg']['id'])
            self.assertIsNone((await db.get(ChatAttachment, 'other')).message_id)
            self.assertEqual(await db.scalar(select(func.count()).select_from(ResearchRun)), 2)

    async def test_single_edit_reuses_files_cache_and_excludes_old_turn_from_actual_input(self):
        first, _ = await self.start(question='EARLIER_REQUIREMENT')
        await self.finish(first['run_id'])
        async with self.factory() as db:
            db.add(ChatAttachment(id='file', filename='plan.txt', kind='document', mime_type='text/plain',
                                  size=12, data=b'PLAN_CONTENT', text='PLAN_CONTENT'))
            await db.flush()
            db.add(AttachmentReadCache(attachment_id='file', cache_key='a' * 64, content='cached facts'))
            await db.commit()
        old = await self.old_turn(attachment_ids=['file'])
        seen = []
        class Client(ReplayChatCompletionClient):
            async def create_stream(self, messages, **kwargs):
                seen.append(str(messages))
                async for result in super().create_stream(messages, **kwargs):
                    yield result
        new, tasks = await self.edit(old['user_msg']['id'])
        with patch('app.routers.single_chat.create_model_client', side_effect=lambda model: Client(['NEW_ANSWER'])):
            await tasks()
        self.assertTrue(seen)
        self.assertIn('Updated requirement', seen[0])
        self.assertIn('EARLIER_REQUIREMENT', seen[0])
        self.assertIn('PLAN_CONTENT', seen[0])
        self.assertNotIn('OBSOLETE_', seen[0])
        async with self.factory() as db:
            visible = await list_messages(db, 'session')
            self.assertEqual([row.content for row in visible], ['EARLIER_REQUIREMENT', 'Updated requirement', 'NEW_ANSWER'])
            self.assertEqual((await db.get(Session, 'session')).message_count, 3)
            self.assertEqual((await db.get(ChatAttachment, 'file')).message_id, new['user_msg']['id'])
            self.assertIsNotNone(await db.get(AttachmentReadCache, ('file', 'a' * 64)))
            self.assertEqual((await db.get(ResearchRun, old['run_id'])).status, 'done')
            snapshot = await session_research(db, 'session')
            self.assertEqual([run['id'] for run in snapshot['runs']], [first['run_id'], new['run_id']])
            self.assertIsNotNone(await db.get(SessionMessage, old['user_msg']['id']))
        await self.engine.dispose()
        async with self.factory() as db:
            self.assertFalse(any('OBSOLETE_' in row.content for row in await list_messages(db, 'session')))

    async def test_discussion_reuses_participants_search_and_task_and_retries_only_once(self):
        old = await self.old_turn(mode='discussion', task_intent='quick', model_ids=['two', 'one'])
        key = uuid4()
        new, tasks = await self.edit(old['user_msg']['id'], key=key)
        replay, duplicate = await self.edit(old['user_msg']['id'], key=key)
        self.assertEqual(new, replay)
        self.assertEqual(len(tasks.tasks), 1)
        self.assertEqual(duplicate.tasks, [])
        with self.assertRaises(HTTPException) as error:
            await self.edit(old['user_msg']['id'], content='different', key=key)
        self.assertEqual(error.exception.status_code, 409)
        async with self.factory() as db:
            run = await db.get(ResearchRun, new['run_id'])
            self.assertEqual(run.options['model_ids'], ['two', 'one'])
            self.assertEqual(run.options['task_intent'], 'quick')
            self.assertEqual(run.options['replaces_message_id'], old['user_msg']['id'])
            self.assertEqual(await db.scalar(select(func.count()).select_from(ResearchRun)), 2)
        with patch('app.services.discussion.debate_service.create_model_client',
                   side_effect=lambda model: ReplayChatCompletionClient(['NEW_DISCUSSION'] * 8)):
            await tasks()
        async with self.factory() as db:
            self.assertEqual((await db.get(ResearchRun, new['run_id'])).status, 'done')
            self.assertFalse(any('OBSOLETE_' in row.content for row in await list_messages(db, 'session')))

    async def test_busy_stale_foreign_and_ai_targets_cannot_replace_messages(self):
        first = await self.old_turn()
        latest, _ = await self.start(question='LATEST')
        with self.assertRaises(HTTPException) as error:
            await self.edit(latest['user_msg']['id'])
        self.assertEqual(error.exception.status_code, 409)
        await self.finish(latest['run_id'])
        with self.assertRaises(HTTPException):
            await self.edit(first['user_msg']['id'])
        async with self.factory() as db:
            db.add(Session(id='foreign'))
            ai = await db.scalar(select(SessionMessage).where(SessionMessage.type == 'ai'))
            await db.commit()
        for message_id, session in ((ai.id, 'session'), (latest['user_msg']['id'], 'foreign')):
            with self.assertRaises(HTTPException) as error:
                await self.edit(message_id, session=session)
            self.assertEqual(error.exception.status_code, 404)
        async with self.factory() as db:
            self.assertEqual(len(await list_messages(db, 'session')), 3)

    async def test_rejected_resend_rolls_back_history_and_preserves_model_configuration(self):
        old = await self.old_turn()
        async with self.factory() as db:
            (await db.get(ModelConfig, 'one')).enabled = False
            await db.commit()
        with self.assertRaises(HTTPException):
            await self.edit(old['user_msg']['id'])
        async with self.factory() as db:
            self.assertEqual(len(await list_messages(db, 'session')), 2)
            self.assertFalse((await db.get(ResearchRun, old['run_id'])).options.get('superseded'))
            self.assertFalse((await db.get(ModelConfig, 'one')).enabled)

    async def test_late_validation_failure_rolls_back_superseded_records(self):
        from app.models.memory import MemorySettings
        async with self.factory() as db:
            db.add(Project(id='project', name='Planning'))
            await db.flush()
            db.add(ProjectSession(session_id='session', project_id='project'))
            await db.commit()
        old = await self.old_turn(task_intent='planning')
        async with self.factory() as db:
            (await db.get(MemorySettings, 'default')).enabled = False
            await db.commit()
        with self.assertRaises(HTTPException) as error:
            await self.edit(old['user_msg']['id'])
        self.assertEqual(error.exception.status_code, 400)
        async with self.factory() as db:
            self.assertEqual(len(await list_messages(db, 'session')), 2)
            self.assertFalse((await db.get(ResearchRun, old['run_id'])).options.get('superseded'))
            self.assertFalse((await db.get(Session, 'session')).is_discussing)

    async def test_old_receipts_and_two_edits_cannot_revive_superseded_turns(self):
        key = uuid4()
        old = await self.old_turn(key=key)
        new, _ = await self.edit(old['user_msg']['id'])
        await self.finish(new['run_id'])
        with self.assertRaises(HTTPException) as error:
            await self.start(key, question='OBSOLETE_CONSTRAINT_20')
        self.assertEqual(error.exception.status_code, 409)
        final, _ = await self.edit(new['user_msg']['id'], content='Second correction')
        async with self.factory() as db:
            self.assertEqual([row.content for row in await list_messages(db, 'session')], ['Second correction'])
            self.assertEqual(final['round'], 3)

    async def test_automatic_memory_is_retracted_but_manual_records_remain(self):
        old = await self.old_turn()
        async with self.factory() as db:
            db.add(Project(id='project', name='Project'))
            await db.flush()
            db.add(ProjectSession(session_id='session', project_id='project'))
            source = [{'message_id': old['user_msg']['id'], 'session_id': 'session',
                       'round': old['round'], 'capture': 'automatic', 'quote': 'OBSOLETE_CONSTRAINT_20'}]
            for name, reason in (('automatic', '自动提取并记录'), ('manual', '用户保存')):
                db.add(MemoryItem(id=name, scope_key='personal', topic=name, active_topic=name,
                    content=name + ' fact', status='confirmed', sources=source))
                db.add(RecordVersion(entity_type='memory', entity_id=name, version=1, snapshot={}, reason=reason))
            await db.commit()
        new, _ = await self.edit(old['user_msg']['id'])
        async with self.factory() as db:
            self.assertEqual((await db.get(MemoryItem, 'automatic')).status, 'archived')
            self.assertEqual((await db.get(MemoryItem, 'manual')).status, 'confirmed')
            snapshot = (await db.get(ResearchRun, new['run_id'])).context_snapshot
            self.assertEqual([item['id'] for item in snapshot['core_memories']], ['manual'])
            self.assertEqual(await recall_project_history(db, 'project', 'OBSOLETE_CONSTRAINT_20'), [])
