"""Interrupt each discussion stage using local fixtures and an optional packaged API."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import runpy
import sys
import tempfile
import threading
from unittest.mock import patch
from uuid import uuid4

helpers = runpy.run_path(str(Path(__file__).with_name("memory-restart.py")))
backend, call = helpers["backend"], helpers["call"]
PARTIAL = "已持久化的部分分析🙂。"


class Gate:
    def __init__(self, stage):
        self.stage = stage
        self.expected = 2 if stage in ("search_plan", "web_search", "proposal", "review", "response") else 1
        self.entered, self.calls = 0, []
        self.reached, self.release, self.lock = threading.Event(), threading.Event(), threading.Lock()

    def wait(self):
        with self.lock:
            self.entered += 1
            if self.entered == self.expected:
                self.reached.set()
        assert self.release.wait(50), "Fixture gate was never released"


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def json_response(self, body):
        encoded = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def chunk(self, text):
        body = {"id": "local-lifecycle", "object": "chat.completion.chunk", "created": 0,
                "model": "local-fixture", "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}
        self.wfile.write(("data: " + json.dumps(body, ensure_ascii=False) + "\n\n").encode())
        self.wfile.flush()

    def do_CONNECT(self):
        # Pause the local proxy before it can connect upstream.
        gate = self.server.gate
        with gate.lock:
            gate.calls.append("web_search")
        try:
            if gate.stage == "web_search":
                gate.wait()
            self.send_error(502)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_POST(self):
        gate = self.server.gate
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        if not body.get("stream"):
            stage = "search_plan"
            reply = json.dumps({"queries": ["official " + body["model"]]})
        else:
            system = body["messages"][0]["content"]
            own = "P1-C1" if body["model"].endswith("one") else "P2-C1"
            other = "P2-C1" if own == "P1-C1" else "P1-C1"
            if "唯一一次作者回应" in system:
                stage, reply = "response", f"[回应 {own}|待核实] 需确认材料费。"
            elif "「提案层」" in system:
                prefix = re.search(r"\[(P\d+)-C1\|事实\]", system)[1]
                stage, reply = "proposal", f"[{prefix}-C1|建议] 核实费用后选择课程。"
            elif "「辩论层」" in system:
                stage, reply = "review", f"[质疑 {other}] 材料费是否超出预算？"
            else:
                stage, reply = "aggregation", "先核实材料费用再决定。"
        with gate.lock:
            gate.calls.append(stage)
        try:
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if stage == gate.stage:
                    self.chunk(PARTIAL)
                    gate.wait()
                self.chunk(reply)
                complete = {"id": "local-lifecycle", "object": "chat.completion.chunk", "created": 0,
                    "model": "local-fixture", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}}
                self.wfile.write(("data: " + json.dumps(complete) + "\n\n").encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            else:
                if stage == gate.stage:
                    gate.wait()
                self.json_response({"id": "local-plan", "object": "chat.completion", "created": 0,
                    "model": body["model"], "choices": [{"index": 0, "message": {"role": "assistant", "content": reply},
                    "finish_reason": "stop"}], "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # The API process was intentionally killed while this request waited.
            pass


def run_stage(entry, server, stage):
    gate = server.gate = Gate(stage)
    with tempfile.TemporaryDirectory(prefix="ai-group-lifecycle-") as folder:
        try:
            with backend(folder, entry, allow_crash=True) as (client, process):
                base = f"http://127.0.0.1:{server.server_port}"
                provider = call(client, "POST", "/api/models/providers", {"name": "Ollama", "api_base": base + "/v1"})
                models = [call(client, "POST", "/api/models/configs", {"name": name, "model_name": "lifecycle-" + name,
                    "provider_id": provider["id"], "api_base": base + "/v1", "api_key": "", "enabled": True,
                    "context_window": 65536})["id"] for name in ("one", "two")]
                assert call(client, "GET", "/api/research/settings") == {
                    "ready": True, "deepseek_enabled": False, "has_api_key": False}
                session = call(client, "POST", "/api/sessions/", {"title": "阶段重启验收", "model_ids": models,
                    "use_memory": False, "recall_history": False})["id"]
                receipt = call(client, "POST", "/api/discussion/start", {"session_id": session,
                    "question": "总预算不得超过 100 元，请比较课程。", "model_ids": models,
                    "web_search": stage in ("search_plan", "web_search"), "request_id": str(uuid4())})
                assert gate.reached.wait(25), f"Did not reach {stage}; calls={gate.calls}"
                if stage not in ("search_plan", "web_search"):
                    # Wait for a durable SSE checkpoint before interrupting the API.
                    found = set()
                    with client.stream("GET", f"/api/discussion/stream/{session}?protocol=2") as stream:
                        for line in stream.iter_lines():
                            if not line.startswith("data: "):
                                continue
                            event = json.loads(line[6:])
                            if event.get("type") == "chunk" and event.get("content") == PARTIAL:
                                found.add(event["msg_id"])
                            if len(found) == gate.expected:
                                break
                before = list(gate.calls)
                process.kill()
                process.wait(timeout=5)
                assert process.returncode != 0, "Expected an abrupt process exit"

            with backend(folder, entry) as client:
                snapshot = call(client, "GET", "/api/research/sessions/" + session)
                assert len(snapshot["runs"]) == 1
                run = snapshot["runs"][0]
                assert run["id"] == receipt["run_id"] and run["status"] == "interrupted", run
                saved = call(client, "GET", "/api/sessions/" + session)
                assert saved["is_discussing"] is False and saved["phase"] == "interrupted"
                assert all(trace["status"] not in ("planning", "searching") for trace in snapshot["searches"])
                assert all(row["status"] != "running" for row in run["stats"]["usage"]["calls"])
                messages = [message for message in saved["messages"] if message["type"] == "ai"]
                if stage in ("search_plan", "web_search"):
                    assert not messages and not snapshot["sources"]
                    if stage == "web_search":
                        assert len(snapshot["searches"]) == gate.expected
                        assert all(item["status"] == "interrupted" for item in snapshot["searches"])
                else:
                    assert "web_search" not in gate.calls
                    interrupted = [message for message in messages if message["metadata"]["status"] == "interrupted"]
                    assert len(interrupted) == gate.expected, interrupted
                    assert all(message["content"] == PARTIAL for message in interrupted)
                    assert not any(message["metadata"]["status"] == "streaming" for message in messages)
                replay = client.get(f"/api/discussion/stream/{session}?protocol=2")
                replay.raise_for_status()
                events = [json.loads(line[6:]) for line in replay.text.splitlines() if line.startswith("data: ")]
                assert events[-1]["status"] == "interrupted"
                assert sum(event["type"] in ("done", "cancel") for event in events) == 1
                assert gate.calls == before, "Restart reissued a provider request"
                print(f"PASS: crash/restart at {stage}; partials, evidence, usage, replay and no repeated calls", flush=True)
        finally:
            gate.release.set()


if __name__ == "__main__":
    entry = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else helpers["DESKTOP_ENTRY"]
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        address = f"http://127.0.0.1:{server.server_port}"
        proxies = {"HTTP_PROXY": address, "HTTPS_PROXY": address, "ALL_PROXY": address,
                   "NO_PROXY": "127.0.0.1,localhost"}
        with patch.dict(os.environ, {**proxies, **{k.lower(): v for k, v in proxies.items()}}):
            for stage in ("search_plan", "web_search", "proposal", "review", "response", "aggregation"):
                run_stage(entry, server, stage)
    finally:
        server.shutdown()
        server.server_close()
