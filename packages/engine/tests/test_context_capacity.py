"""Document-review inputs use actual model capacity and preserve evidence identity."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from autogen_core import CancellationToken

from app.services.attachments.reading import AttachmentReader
from app.services.discussion.context import count_tokens, local_encoder
from app.services.discussion.input_context import fit_input
from app.services.web_search.research import evidence_context
from test_attachment_reading import document, model, reply


def sources():
    return [{'id': f'W{i:012x}', 'kind': 'web', 'model_id': f'model-{i // 18}',
             'title': f'Official requirement {i}', 'url': f'https://example.invalid/{i}',
             'excerpt': f'BEGIN-{i} ' + 'Relevant requirement and verified limitation. ' * 45 + f' END-{i}'}
            for i in range(105)]


class EvidenceCapacityTests(unittest.TestCase):
    def test_105_sources_and_peer_opinions_fit_without_fixed_6000_token_cap(self):
        evidence = sources()
        sections = [f'MODEL-{i}: ' + 'Specific architecture assessment. ' * 200 for i in range(6)]
        def deliver(window):
            return fit_input(context_window=window, system_prompt='Analyze honestly.',
                question='Product requirements: ' + 'Preserve user constraints. ' * 3000,
                history=[], sources=evidence, discussion_sections=sections, reserved_output_tokens=16384)

        window = 131072
        prompt, _, selected, stats = deliver(window)
        if local_encoder() is None:
            self.assertLessEqual(stats['estimated_input_tokens'] + 16384, int(window * .85))
            self.assertTrue(stats['omitted_source_ids'] or stats['truncated_source_ids'])
            self.assertEqual({s['model_id'] for s in selected}, {s['model_id'] for s in evidence})
            self.assertTrue(all(s['excerpt'] in prompt for s in selected))
            window = 524288
            prompt, _, selected, stats = deliver(window)
        self.assertGreater(count_tokens(evidence_context(evidence, max_chars=None)), 6000)
        self.assertEqual(len(selected), 105)
        self.assertEqual(stats['omitted_source_ids'], [])
        self.assertEqual(stats['truncated_source_ids'], [])
        self.assertEqual(stats['compressed_discussion_sections'], 0)
        self.assertTrue(all(section in prompt for section in sections))
        self.assertTrue(all(source['excerpt'] in prompt for source in evidence))
        self.assertLess(stats['estimated_input_tokens'] + stats['reserved_output_tokens'], int(window * .85))

    def test_small_context_balances_researchers_and_reports_actual_selection(self):
        evidence = sources()
        prompt, _, selected, stats = fit_input(context_window=8192, system_prompt='Analyze honestly.',
            question='Hard constraint 4173.', history=[], sources=evidence, reserved_output_tokens=2048)
        self.assertEqual({item['model_id'] for item in selected}, {item['model_id'] for item in evidence})
        self.assertTrue(stats['omitted_source_ids'])
        self.assertTrue(stats['truncated_source_ids'])
        self.assertIn('Hard constraint 4173.', prompt)
        self.assertTrue(all(source['id'] in prompt and source['excerpt'] in prompt for source in selected))
        self.assertTrue(all(identifier not in prompt for identifier in stats['omitted_source_ids']))
        self.assertLessEqual(stats['estimated_input_tokens'] + 2048, int(8192 * .85))
        self.assertEqual(stats['source_visible_chars'], {item['id']: len(item['excerpt']) for item in selected})

    def test_explicit_user_budget_is_still_respected(self):
        _, _, selected, stats = fit_input(context_window=131072, system_prompt='Analyze.', question='User constraint.',
            history=[{'content': 'Earlier useful conversation.'}], sources=sources(), max_input_tokens=4500,
            reserved_output_tokens=16384)
        self.assertTrue(selected)
        self.assertLessEqual(stats['estimated_input_tokens'], 4500)
        self.assertTrue(stats['omitted_source_ids'])


class AttachmentCapacityTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_reviewer_receives_full_documents_when_they_fit(self):
        models = [model(False) for _ in range(6)]
        for index, current in enumerate(models):
            current.id, current.name, current.context_window = str(index), f'Model {index}', 131072
        client = SimpleNamespace(create=AsyncMock(return_value=reply()))
        reader = AttachmentReader(None, models, clients={item.id: client for item in models})
        reader.loaded = True
        first = document('PLAN START\n' + 'Product constraint and dependency. ' * 1500 + '\nPLAN END')
        second = document('FRAMEWORK START\n' + 'Architecture decision and open question. ' * 1500 + '\nFRAMEWORK END')
        second.id = 'framework'
        self.assertGreater(count_tokens(first.text + second.text), 9000)
        available = 40000
        if local_encoder() is None:
            hits = 0
            for current in models:
                text, stats = await reader.prepare([first, second], 'Analyze all requirements', current, client,
                    None, 'review', available, CancellationToken())
                self.assertTrue(all(s['mode'] == 'traversal' and s['coverage'] == 'complete' for s in stats))
                self.assertTrue(all(0 < s['read_parts'] == s['total_parts'] for s in stats))
                self.assertIn('Evidence retained', text)
                if not hits:
                    hits = client.create.await_count
                    self.assertGreater(hits, 1)
                self.assertEqual(client.create.await_count, hits)
                current.context_window = 262144
            available = 160000
            client.create.reset_mock()
        for current in models:
            text, stats = await reader.prepare([first, second], 'Analyze all requirements', current, client,
                None, 'review', available, CancellationToken())
            self.assertEqual([item['mode'] for item in stats], ['full', 'full'])
            self.assertIn(first.text, text)
            self.assertIn(second.text, text)
        client.create.assert_not_called()
