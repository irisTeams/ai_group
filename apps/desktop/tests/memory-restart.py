"""Check model inputs after restart, memory correction and deletion.

Pass the packaged API executable to test a release build.
"""
from collections import deque
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

import httpx

DESKTOP_ENTRY = Path(__file__).resolve().parents[1] / "service.py"
CAPTURED = []


class ModelRecorder(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        CAPTURED.append(body)
        reply = "本地模拟回复，已收到上下文。" if body.get("stream") else "重启记忆验收"
        if not body.get("stream"):
            try:
                payload = json.loads(body["messages"][-1]["content"])
            except (ValueError, KeyError, TypeError):
                payload = {}
            if isinstance(payload, dict) and "user_messages" in payload:
                memories = []
                for message in payload["user_messages"]:
                    quote = "我的长期学习预算为 6820 元。"
                    if quote in message["content"]:
                        memories.append({"topic": "长期学习预算", "kind": "constraint", "quote": quote,
                                         "source_message_id": message["id"]})
                reply = json.dumps({"memories": memories}, ensure_ascii=False)
        usage = {"prompt_tokens": 120, "completion_tokens": 20, "total_tokens": 140}
        base = {"id": "isolated-recorder", "created": 0, "model": "desktop-test"}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json")
        self.end_headers()
        if body.get("stream"):
            chunks = [
                {**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply}, "finish_reason": None}]},
                {**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage},
            ]
            for chunk in chunks:
                self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.wfile.write(json.dumps({**base, "object": "chat.completion", "choices": [{"index": 0,
                "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}], "usage": usage}).encode())


@contextmanager
def backend(folder, entry, *, allow_crash=False):
    token = secrets.token_hex(32)
    env = {**os.environ, "AI_GROUP_DESKTOP_DATA": str(folder), "AI_GROUP_DESKTOP_TOKEN": token,
           "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    command = [str(entry)] if entry.suffix == ".exe" else [sys.executable, str(entry)]
    process = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    ready, errors = queue.Queue(), deque(maxlen=40)
    def read_output():
        for line in process.stdout:
            if line.startswith("AI_GROUP_READY "):
                ready.put(json.loads(line.removeprefix("AI_GROUP_READY "))["port"])
        ready.put(None)
    def read_errors():
        for line in process.stderr:
            errors.append(line)
    threading.Thread(target=read_output, daemon=True).start()
    threading.Thread(target=read_errors, daemon=True).start()
    try:
        port = ready.get(timeout=60)
        assert port, "Isolated backend failed to start: " + "".join(errors)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"x-ai-group-desktop": token},
                          timeout=20, follow_redirects=True) as client:
            yield (client, process) if allow_crash else client
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
            raise AssertionError("Isolated backend did not exit cleanly")
        assert allow_crash or process.returncode == 0, "Backend process failed: " + "".join(errors)


def call(client, method, path, payload=None):
    response = client.request(method, path, **({"json": payload} if payload is not None else {}))
    assert response.is_success, f"{method} {path}: {response.status_code} {response.text}"
    return response.json()


def session(client, project_id, model_id):
    return call(client, "POST", "/api/sessions/", {"title": "进程重启验收", "project_id": project_id,
        "model_ids": [model_id]})["id"]


def chat(client, session_id, model_id, marker):
    before = len(CAPTURED)
    receipt = call(client, "POST", "/api/chat/send", {"session_id": session_id, "model_id": model_id,
        "message": marker + "：根据当前学习预算和进展安排下一步。", "request_id": str(uuid4())})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        snapshot = call(client, "GET", "/api/research/sessions/" + session_id)
        run = next(item for item in snapshot["runs"] if item["id"] == receipt["run_id"])
        if run["status"] not in ("queued", "running", "cancelling"):
            assert run["status"] == "done", run
            sent = [body for body in CAPTURED[before:] if body.get("stream")]
            assert len(sent) == 1, "Each accepted single chat must reach the recorder once"
            return receipt, run, json.dumps(sent[0]["messages"], ensure_ascii=False)
        time.sleep(.1)
    raise AssertionError("Isolated chat did not finish")


def main():
    entry = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DESKTOP_ENTRY
    server = ThreadingHTTPServer(("127.0.0.1", 0), ModelRecorder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="ai-group-memory-process-") as folder:
            with backend(folder, entry) as client:
                endpoint = f"http://127.0.0.1:{server.server_port}/v1"
                provider = call(client, "POST", "/api/models/providers", {"name": "Ollama", "api_base": endpoint})
                model = call(client, "POST", "/api/models/configs", {"name": "Restart recorder", "model_name": "desktop-test",
                    "provider_id": provider["id"], "api_base": endpoint, "api_key": "", "enabled": True})["id"]
                project = call(client, "POST", "/api/projects", {"name": "课程规划", "profile": {"goal": "完成课程作品集", "constraints": "每周最多五小时"}})
                other = call(client, "POST", "/api/projects", {"name": "隔离项目", "include_personal": False})
                first = session(client, project["id"], model)
                receipt, _, _ = chat(client, first, model, "PROCESS_ONE_INITIAL")
                source_ids = [receipt["user_msg_id"]]
                memory_input = {"scope_key": project["id"], "topic": "学习预算", "kind": "constraint", "content": "预算不超过 7300 元", "source_message_ids": source_ids}
                memory = call(client, "POST", "/api/memory/items", memory_input)
                for data in [
                    {"scope_key": project["id"], "topic": "候选", "content": "UNCONFIRMED_99123", "status": "candidate"},
                    {"scope_key": project["id"], "topic": "过期", "content": "EXPIRED_88776", "expires_at": "2000-01-01T00:00:00Z"},
                    {"scope_key": other["id"], "topic": "隔离", "content": "OTHER_PROJECT_44556"},
                    {"scope_key": "personal", "topic": "学习偏好", "content": "PERSONAL_MORNING_22334"},
                ]:
                    call(client, "POST", "/api/memory/items", data)
                decision = call(client, "POST", f"/api/projects/{project['id']}/decisions", {"title": "先完成基础课程",
                    "choice": "基础课程优先，暂缓购买高级班", "review_condition": "预算变化时复盘", "source_message_ids": source_ids,
                    "milestones": [{"title": "完成第一章", "status": "doing", "progress": "已完成练习一"}]})
                _, original, sent = chat(client, first, model, "PROCESS_ONE_WITH_MEMORY")
                assert "7300" in sent and "已完成练习一" in sent

            with backend(folder, entry) as client:
                second = session(client, project["id"], model)
                _, recalled, sent = chat(client, second, model, "PROCESS_TWO_RECALL")
                for expected in ("7300", "每周最多五小时", "基础课程优先", "已完成练习一", "PERSONAL_MORNING_22334"):
                    assert expected in sent, expected
                for excluded in ("UNCONFIRMED_99123", "EXPIRED_88776", "OTHER_PROJECT_44556"):
                    assert excluded not in sent, excluded
                assert recalled["context_snapshot"]["decisions"][0]["id"] == decision["id"]
                call(client, "PUT", f"/api/memory/items/{memory['id']}", {**memory_input, "content": "预算调整为 5100 元", "expected_version": 1})
                call(client, "PUT", f"/api/projects/{project['id']}", {"name": project["name"], "expected_version": 1,
                    "profile": {**project["profile"], "constraints": "每周最多三小时"}})
                _, corrected, sent = chat(client, second, model, "PROCESS_TWO_CORRECTION")
                assert "5100" in sent and "每周最多三小时" in sent
                assert corrected["context_snapshot"]["changes"], "Changed constraints must be explicitly supplied"
                assert "说明约束变化" in sent
                saved = call(client, "GET", "/api/research/sessions/" + first)
                previous = next(item for item in saved["runs"] if item["id"] == original["id"])
                assert previous["context_snapshot"] == original["context_snapshot"], "Old evidence snapshot changed"
                assert previous["stats"]["usage"]["reported_input_tokens"] >= 120
                call(client, "DELETE", f"/api/memory/items/{memory['id']}?expected_version=2")
                isolated = session(client, other["id"], model)
                _, _, sent = chat(client, isolated, model, "PROCESS_TWO_ISOLATION")
                assert "OTHER_PROJECT_44556" in sent
                assert all(value not in sent for value in ("5100", "7300", "基础课程优先", "PERSONAL_MORNING_22334"))

            with backend(folder, entry) as client:
                third = session(client, project["id"], model)
                _, forgotten, sent = chat(client, third, model, "PROCESS_THREE_FORGOTTEN")
                assert all(value not in sent for value in ("5100", "7300", "UNCONFIRMED_99123", "EXPIRED_88776", "OTHER_PROJECT_44556"))
                assert "基础课程优先" in sent and "已完成练习一" in sent and "每周最多三小时" in sent
                assert memory["id"] not in [item["id"] for item in forgotten["context_snapshot"]["core_memories"]]
                excluded = forgotten["context_snapshot"]["excluded_history_rounds"]
                assert any(item["session_id"] == first and item["round"] == 1 for item in excluded)
                versions = call(client, "GET", f"/api/records/memory/{memory['id']}/versions")
                assert "7300" not in json.dumps(versions) and "5100" not in json.dumps(versions)
            print("PASS: three real process starts; cross-session model inputs, corrected constraints, decisions/milestones, immutable snapshots, usage persistence, candidate/expiry exclusion, project isolation and durable forgetting")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
