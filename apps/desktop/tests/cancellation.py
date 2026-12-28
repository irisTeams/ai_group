"""Check cancellation against a silent local provider using the supplied API executable."""
import os
os.environ['NO_PROXY'] = '127.0.0.1,localhost'
import json
import runpy
import sys
import select
import socket
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

helpers = runpy.run_path(str(Path(__file__).with_name('memory-restart.py')))
backend, call = helpers['backend'], helpers['call']
records = []

class Provider(BaseHTTPRequestHandler):
    silent_headers = False
    protocol_version = 'HTTP/1.1'
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        content = body['messages'][-1]['content']
        segment = None
        if not body.get('stream') and isinstance(content, str) and content.startswith('{'):
            header, _, excerpt = content.partition('\n')
            data = json.loads(header)
            if 'segment' in data:
                assert data['task'] and '规划约束' in excerpt
                segment = data['segment'], data['segments']
        record = {'stream': bool(body.get('stream')), 'closed': threading.Event(), 'segment': segment}
        records.append(record)
        print('provider_enter', len(records), record['stream'], record['segment'], flush=True)
        if not self.silent_headers:
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if record['stream'] else 'application/json')
            self.send_header('Connection', 'close')
            self.end_headers()
            if record['stream']:
                chunk = {'id': 'local-audit', 'object': 'chat.completion.chunk', 'created': 0, 'model': 'audit',
                    'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': '已生成的部分内容。'}, 'finish_reason': None}]}
                self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
            else:
                self.wfile.write(b'{')
            self.wfile.flush()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                pass  # Deliberately silent provider after its first chunk
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                record['closed'].set()
                print('provider_write_closed', record['stream'], flush=True)
                return
            readable, _, _ = select.select([self.connection], [], [], .05)
            if readable:
                try:
                    if not self.connection.recv(1, socket.MSG_PEEK):
                        record['closed'].set()
                        print('provider_closed', record['stream'], flush=True)
                        return
                except OSError:
                    record['closed'].set()
                    print('provider_reset', record['stream'], flush=True)
                    return
        print('provider_wait_expired', record['stream'], flush=True)

def until(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.03)
    raise AssertionError('Cancellation condition did not complete in time')

def main():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix='ai-group-stop-audit-') as folder:
            entry = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else helpers['DESKTOP_ENTRY']
            with backend(folder, entry) as client:
                endpoint = f'http://127.0.0.1:{server.server_port}/v1'
                provider = call(client, 'POST', '/api/models/providers', {'name': 'Ollama', 'api_base': endpoint})
                models = [call(client, 'POST', '/api/models/configs', {'name': f'Audit {i}', 'model_name': 'audit',
                    'provider_id': provider['id'], 'api_base': endpoint, 'api_key': '', 'enabled': True,
                    'context_window': 16384})['id'] for i in range(2)]
                call(client, 'PUT', '/api/memory/settings', {'enabled': False, 'recall_history': False, 'suggest_after_run': False})
                for mode in ('single', 'discussion', 'file_reading', 'auto_title', 'waiting_headers'):
                    Provider.silent_headers = mode == 'waiting_headers'
                    session = call(client, 'POST', '/api/sessions/', {'title': '新讨论' if mode == 'auto_title' else '停止验证', 'model_ids': models})['id']
                    payload = {'session_id': session, 'request_id': str(uuid4())}
                    if mode == 'discussion':
                        route = '/api/discussion/start'
                        payload.update(question='分析这份规划', model_ids=models)
                    else:
                        route = '/api/chat/send'
                        payload.update(message='分析这份规划', model_id=models[0])
                    if mode == 'file_reading':
                        response = client.post('/api/attachments', files={'file': ('plan.txt', ('这是规划约束，需要保留。\n' * 1600).encode(), 'text/plain')})
                        assert response.is_success, response.text
                        payload['attachment_ids'] = [response.json()['id']]
                    offset = len(records)
                    receipt = call(client, 'POST', route, payload)
                    # Stop with both readers active, before the next queued segment.
                    expected = 2 if mode in ('discussion', 'auto_title', 'file_reading') else 1
                    until(lambda: len(records) - offset >= expected)
                    if mode == 'file_reading':
                        assert all(record['segment'] for record in records[offset:]), 'Missing file reading metadata'
                        segments = sorted(record['segment'] for record in records[offset:])
                        assert [i for i, _ in segments] == [1, 2] and min(n for _, n in segments) > 2, segments
                    if mode not in ('file_reading', 'waiting_headers'):
                        seen = set()
                        def watch():
                            with client.stream('GET', '/api/discussion/stream/' + session) as response:
                                for line in response.iter_lines():
                                    if line.startswith('data: '):
                                        event = json.loads(line[6:])
                                        if event.get('type') == 'chunk' and '已生成的部分内容' in event.get('content', ''):
                                            seen.add(event['msg_id'])
                                        if event.get('type') in ('done', 'cancel'):
                                            return
                        observer = threading.Thread(target=watch, daemon=True)
                        observer.start()
                        until(lambda: len(seen) >= (2 if mode == 'discussion' else 1))
                    before = len(records)
                    started = time.monotonic()
                    call(client, 'POST', '/api/discussion/cancel/' + session, {'run_id': receipt['run_id']})
                    until(lambda: not call(client, 'GET', '/api/sessions/' + session)['is_discussing'])
                    print('local_finished', mode, round(time.monotonic() - started, 3), flush=True)
                    until(lambda: all(r['closed'].is_set() for r in records[offset:]), timeout=2)
                    if mode == 'auto_title':
                        time.sleep(1)
                        assert all(r['closed'].is_set() for r in records[offset:])
                    time.sleep(.15)
                    if mode == 'auto_title':
                        saved = call(client, 'GET', '/api/sessions/' + session)
                        titles = call(client, 'GET', '/api/sessions/')['items']
                        assert saved['title'] == '新讨论'
                        assert next(item for item in titles if item['id'] == session)['title_status'] == 'cancelled'
                    snapshot = call(client, 'GET', '/api/research/sessions/' + session)
                    assert snapshot['runs'][0]['status'] == 'cancelled'
                    assert len(records) == before, 'New provider request after stop'
                    messages = call(client, 'GET', '/api/sessions/' + session)['messages']
                    if mode not in ('file_reading', 'waiting_headers'):
                        assert any('已生成的部分内容' in m['content'] for m in messages if m['type'] == 'ai')
                    print(json.dumps({'mode': mode, 'cancel_seconds': round(time.monotonic() - started, 3),
                        'upstream_connections_closed': sum(r['closed'].is_set() for r in records[offset:]), 'new_requests_after_stop': len(records) - before,
                        'terminal_status': 'cancelled'}, ensure_ascii=False), flush=True)
    finally:
        server.shutdown()
        server.server_close()

if __name__ == '__main__':
    main()
