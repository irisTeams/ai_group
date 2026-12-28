"""Verify editing and resending messages in an isolated workspace."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import runpy
import sys
import tempfile
import threading
import time
from uuid import uuid4

helpers = runpy.run_path(str(Path(__file__).with_name('memory-restart.py')))
backend, call = helpers['backend'], helpers['call']
captured = helpers['CAPTURED']


def wait_done(client, session_id, run_id):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        runs = call(client, 'GET', '/api/research/sessions/' + session_id)['runs']
        run = next(item for item in runs if item['id'] == run_id)
        if run['status'] not in ('queued', 'running', 'cancelling'):
            assert run['status'] == 'done', run
            return
        time.sleep(.1)
    raise AssertionError('Isolated resend did not finish')


def main():
    entry = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else helpers['DESKTOP_ENTRY']
    server = ThreadingHTTPServer(('127.0.0.1', 0), helpers['ModelRecorder'])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix='ai-group-message-edit-') as folder:
            with backend(folder, entry) as client:
                endpoint = f'http://127.0.0.1:{server.server_port}/v1'
                provider = call(client, 'POST', '/api/models/providers', {'name': 'Ollama', 'api_base': endpoint})
                model = call(client, 'POST', '/api/models/configs', {'name': 'Edit recorder', 'model_name': 'desktop-test',
                    'provider_id': provider['id'], 'api_base': endpoint, 'api_key': '', 'enabled': True})['id']
                call(client, 'PUT', '/api/memory/settings', {'enabled': False, 'recall_history': False, 'suggest_after_run': False})
                session = call(client, 'POST', '/api/sessions/', {'title': '消息编辑验收', 'model_ids': [model]})['id']
                response = client.post('/api/attachments', files={'file': ('plan.txt', b'KEEP_PLAN_ATTACHMENT', 'text/plain')})
                assert response.is_success, response.text
                attachment = response.json()['id']
                original = call(client, 'POST', '/api/chat/send', {'session_id': session, 'model_id': model,
                    'message': 'OBSOLETE_QUESTION', 'attachment_ids': [attachment], 'request_id': str(uuid4())})
                wait_done(client, session, original['run_id'])
                before = len(captured)
                payload = {'content': 'CORRECTED_QUESTION', 'request_id': str(uuid4())}
                url = f"/api/sessions/{session}/messages/{original['user_msg']['id']}/resend"
                replacement = call(client, 'POST', url, payload)
                retry = call(client, 'POST', url, payload)
                assert retry['run_id'] == replacement['run_id']
                wait_done(client, session, replacement['run_id'])
                requests = [body for body in captured[before:] if body.get('stream')]
                assert len(requests) == 1
                actual_input = json.dumps(requests[0]['messages'])
                assert 'CORRECTED_QUESTION' in actual_input and 'KEEP_PLAN_ATTACHMENT' in actual_input
                assert 'OBSOLETE_QUESTION' not in actual_input
            before_restart = len(captured)
            with backend(folder, entry) as client:
                snapshot = call(client, 'GET', '/api/sessions/' + session)
                users = [message for message in snapshot['messages'] if message['type'] == 'user']
                assert len(users) == 1 and users[0]['content'] == 'CORRECTED_QUESTION'
                assert users[0]['metadata']['attachments'][0]['id'] == attachment
                assert len(call(client, 'GET', '/api/research/sessions/' + session)['runs']) == 1
                assert len(captured) == before_restart
        print('PASS: packaged edit/resend, attachment reuse, idempotency and restart persistence')
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
