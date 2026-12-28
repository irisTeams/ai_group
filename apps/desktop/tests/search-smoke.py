"""Exercise a normal chat with a local planner in a disposable desktop profile.

--offline only exercises failures through a loopback CONNECT proxy.
--allow-public-search also sends one fixed public query through normal failover.
No external chat model, user credentials or paid search API is involved.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import runpy
import ssl
import tempfile
import threading
import time
from unittest.mock import patch
from uuid import uuid4


helpers = runpy.run_path(str(Path(__file__).with_name("memory-restart.py")))
backend, call = helpers["backend"], helpers["call"]
PUBLIC = {
    "exa": "mcp.exa.ai:443", "parallel": "mcp.parallel.ai:443",
    "firecrawl": "api.firecrawl.dev:443", "keenable": "api.keenable.ai:443",
}
QUERY = "site:python.org Python 3.12 release notes"


class Planner(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_CONNECT(self):
        # This fixture rejects every tunnel without opening an upstream socket.
        private = any(name in self.headers for name in ("Authorization", "Cookie", "X-AI-Group-Desktop"))
        self.server.tunnels.append((self.path, private))
        self.send_error(502)

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        base = {"id": "local-search-test", "created": 0, "model": "local-search"}
        usage = {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30}
        stream = body.get("stream")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.end_headers()
        if stream:
            self.server.answers.append(json.dumps(body["messages"]))
            for text, finish in [("Local fixture answer.", None), ("", "stop")]:
                result = {**base, "object": "chat.completion.chunk", "usage": usage,
                          "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(result) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            plan = json.dumps({"queries": [QUERY]})
            result = {**base, "object": "chat.completion", "usage": usage, "choices": [
                {"index": 0, "message": {"role": "assistant", "content": plan}, "finish_reason": "stop"}]}
            self.wfile.write(json.dumps(result).encode())


def exercise(client, base):
    settings = call(client, "GET", "/api/research/settings")
    assert settings == {"ready": True, "deepseek_enabled": False, "has_api_key": False}
    provider = call(client, "POST", "/api/models/providers", {"name": "Ollama", "api_base": base})
    model = call(client, "POST", "/api/models/configs", {
        "name": "Local search planner", "model_name": "local-search", "enabled": True,
        "provider_id": provider["id"], "api_base": base, "api_key": "", "context_window": 65536,
    })["id"]
    session = call(client, "POST", "/api/sessions/", {"title": "Search probe", "model_ids": [model],
                   "use_memory": False, "recall_history": False})["id"]
    receipt = call(client, "POST", "/api/chat/send", {"session_id": session, "model_id": model,
                   "message": "Find public Python release notes.", "web_search": True, "request_id": str(uuid4())})
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        snapshot = call(client, "GET", f"/api/research/sessions/{session}")
        run = next(item for item in snapshot["runs"] if item["id"] == receipt["run_id"])
        if run["status"] in ("queued", "running", "cancelling"):
            time.sleep(.15)
            continue
        sources = [item for item in snapshot["sources"] if item["kind"] == "web"]
        assert run["status"] == ("done" if sources else "partial"), (run["status"], run.get("error"))
        traces = snapshot["searches"]
        assert 1 <= len(traces) <= len(PUBLIC)
        assert all(item["query"] == QUERY and item["provider"] in PUBLIC for item in traces)
        assert [item["provider"] for item in traces] == list(PUBLIC)[:len(traces)]
        assert call(client, "GET", "/api/research/settings") == settings
        return traces, sources
    raise AssertionError("The search test did not finish in time")


def run(entry: Path, *, public: bool):
    if entry.suffix == ".exe":
        bundle = entry.parent / "_internal" / "certifi" / "cacert.pem"
    else:
        import certifi
        bundle = Path(certifi.where())
    assert ssl.create_default_context(cafile=str(bundle)).cert_store_stats()["x509_ca"] > 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Planner)
    server.tunnels, server.answers = [], []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    bypass = os.environ.get("NO_PROXY", os.environ.get("no_proxy", ""))
    env = {"NO_PROXY": "127.0.0.1,localhost," + bypass if public else "127.0.0.1,localhost"}
    if not public:
        env.update(HTTP_PROXY=origin, HTTPS_PROXY=origin, ALL_PROXY=origin, SSL_CERT_FILE=str(bundle))
    try:
        with patch.dict(os.environ, {**env, **{k.lower(): v for k, v in env.items()}}), \
                tempfile.TemporaryDirectory(prefix="ai-group-search-") as folder, backend(folder, entry) as client:
            traces, sources = exercise(client, origin + "/v1")
            assert len(server.answers) == 1
            if public:
                assert sources, "No usable public results. Check network, provider status and proxy."
                assert all(item["url"].startswith(("https://", "http://")) and item["excerpt"] for item in sources)
                assert sources[0]["id"] in server.answers[0], "Web evidence missing from local answer prompt"
                print(f"PASS: {len(sources)} public sources from {traces[-1]['provider']} reached the local model")
            else:
                assert server.tunnels == [(host, False) for host in PUBLIC.values()]
                assert not sources and all(item["status"] == "failed" for item in traces)
                print("PASS: automatic failover through loopback proxy, no credentials or fake evidence")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entry", type=Path, nargs="?", help="apps/desktop/service.py or packaged ai-group-api.exe")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Use only the loopback failure fixture")
    mode.add_argument("--allow-public-search", action="store_true", help="Also allow one public query with failover")
    args = parser.parse_args()
    if not (args.offline or args.allow_public_search):
        parser.exit(message="SKIP: choose --offline or --allow-public-search\n")
    if not args.entry or not args.entry.is_file():
        parser.error("Provide the backend entry point")
    run(args.entry.resolve(), public=False)
    if args.allow_public_search:
        run(args.entry.resolve(), public=True)
