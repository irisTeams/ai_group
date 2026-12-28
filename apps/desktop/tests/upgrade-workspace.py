"""Upgrade a synthetic v0.3.17 workspace in place. Both API entry points are explicit."""
import argparse
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("harness", Path(__file__).with_name("memory-restart.py"))
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


class Recorder(h.ModelRecorder):
    searches = []
    attempted_tunnels = []

    def do_CONNECT(self):
        self.attempted_tunnels.append(self.path)
        self.send_error(502)

    def do_POST(self):
        if self.path != "/search":
            return super().do_POST()
        query = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["query"]
        self.searches.append((query, self.headers.get("Authorization")))
        body = json.dumps({"results": [{"url": "https://example.org/curriculum",
                           "title": "Curriculum", "snippet": "Four lessons per month."}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def seed(client, origin):
    endpoint = origin + "/v1"
    provider = h.call(client, "POST", "/api/models/providers", {"name": "Ollama", "api_base": endpoint})
    model_id = h.call(client, "POST", "/api/models/configs", {
        "name": "Upgrade recorder", "model_name": "desktop-test", "provider_id": provider["id"],
        "api_base": endpoint, "api_key": "", "enabled": True,
    })["id"]
    h.call(client, "PUT", "/api/research/settings", {
        "enabled": True, "provider": "custom", "api_base": origin + "/search", "api_key": "fixture-only",
        "max_results": 3, "timeout_seconds": 10,
    })
    # Confirm the credential worked before migration.
    result = h.call(client, "POST", "/api/research/test", {
        "query": "course options", "settings": {"provider": "custom", "api_base": origin + "/search"},
    })
    assert result["result_count"] == 1
    assert Recorder.searches == [("course options", "Bearer fixture-only")]
    h.call(client, "PUT", "/api/memory/settings", {
        "enabled": True, "recall_history": False, "suggest_after_run": False,
    })
    h.call(client, "POST", "/api/memory/items", {
        "scope_key": "personal", "topic": "学习时间", "content": "每周学习六小时",
    })
    kb = h.call(client, "POST", "/api/knowledge/bases", {"name": "课程明细"})["id"]
    response = client.post(f"/api/knowledge/bases/{kb}/upload", files={
        "file": ("fees.txt", "学习预算上限为 3817 元，含教材。".encode(), "text/plain"),
    })
    assert response.status_code == 202, response.text
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        docs = h.call(client, "GET", f"/api/knowledge/bases/{kb}/documents")["items"]
        if docs and docs[0]["stage"] == "ready":
            break
        time.sleep(.1)
    else:
        raise AssertionError("The old workspace did not finish indexing")
    project = h.call(client, "POST", "/api/projects", {"name": "进修", "knowledge_base_ids": [kb]})
    session = h.session(client, project["id"], model_id)
    receipt, run, sent = h.chat(client, session, model_id, "OLD_WORKSPACE")
    assert "3817" in sent and "每周学习六小时" in sent
    return session, model_id, receipt["user_msg_id"], run


def verify_search(client, origin, *, saved=False):
    settings = h.call(client, "GET", "/api/research/settings")
    assert settings == {"ready": True, "deepseek_enabled": False, "has_api_key": saved}
    obsolete = {"enabled": True, "provider": "custom", "api_base": origin + "/search",
                "api_key": "fixture-only"}
    for response in (
        client.put("/api/research/settings", json=obsolete),
        client.post("/api/research/test", json={"settings": obsolete, "query": "course options"}),
    ):
        assert response.status_code == 422
        assert "fixture-only" not in response.text and origin not in response.text
    if not saved:
        # An old custom key is never reinterpreted as a DeepSeek credential.
        missing = client.post("/api/research/test", json={"settings": {"deepseek_enabled": False}})
        assert missing.status_code == 400 and "fixture-only" not in missing.text
    assert h.call(client, "GET", "/api/research/settings") == settings
    assert Recorder.searches == [("course options", "Bearer fixture-only")]
    assert not Recorder.attempted_tunnels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path, help="Previous desktop service script or ai-group-api.exe")
    parser.add_argument("candidate", type=Path, help="Candidate apps/desktop/service.py or ai-group-api.exe")
    args = parser.parse_args()
    server = h.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        proxies = {"HTTP_PROXY": origin, "HTTPS_PROXY": origin, "ALL_PROXY": origin,
                   "NO_PROXY": "127.0.0.1,localhost"}
        with patch.dict(os.environ, {**proxies, **{k.lower(): v for k, v in proxies.items()}}), \
                tempfile.TemporaryDirectory(prefix="ai-group-upgrade-") as folder:
            with h.backend(folder, args.previous.resolve(strict=True)) as client:
                session, model, message_id, previous = seed(client, origin)
            with h.backend(folder, args.candidate.resolve(strict=True)) as client:
                entry = h.call(client, "GET", f"/api/sessions/{session}?round_limit=20")
                assert entry["messages"][0]["id"] == message_id
                assert entry["timeline"]["research"]["runs"][0]["context_snapshot"] == previous["context_snapshot"]
                assert not h.call(client, "GET", "/api/memory/settings")["suggest_after_run"]
                _, current, sent = h.chat(client, session, model, "UPGRADED_WORKSPACE")
                assert current["round"] == 2 and "3817" in sent and "每周学习六小时" in sent
                assert "OLD_WORKSPACE" in sent and "UPGRADED_WORKSPACE" in sent
                verify_search(client, origin)
                saved = h.call(client, "PUT", "/api/research/settings", {
                    "deepseek_enabled": False, "api_key": "disabled-test-only",
                })
                assert saved == {"ready": True, "deepseek_enabled": False, "has_api_key": True}
            with h.backend(folder, args.candidate.resolve(strict=True)) as client:
                verify_search(client, origin, saved=True)
                entry = h.call(client, "GET", f"/api/sessions/{session}?round_limit=20")
                assert len(entry["timeline"]["research"]["runs"]) == 2
                serialized = json.dumps(entry)
                assert "fixture-only" not in serialized and "disabled-test-only" not in serialized
            uri = (Path(folder) / "workspace.db").as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                old = db.execute("SELECT provider, api_key, max_results, timeout_seconds "
                                 "FROM search_configs WHERE id = 'default'").fetchone()
                assert (old[0], *old[2:]) == ("custom", 3, 10)
                if os.name == "nt":
                    assert isinstance(old[1], bytes) and b"fixture-only" not in old[1]
                    assert b"fixture-only" not in (Path(folder) / "workspace.db").read_bytes()
                else:
                    assert old[1] == "fixture-only"
        print("PASS: history, memory and files preserved; legacy search key inert, DeepSeek remains paused")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
