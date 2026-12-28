"""Verify retrieval, reranking and chat against local model fixtures."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("harness", Path(__file__).with_name("memory-restart.py"))
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


class RetrievalRecorder(h.ModelRecorder):
    embedding_calls = 0
    rerank_calls = 0

    def do_POST(self):
        if self.path not in ("/v1/embeddings", "/v1/rerank"):
            return super().do_POST()
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("embeddings"):
            type(self).embedding_calls += 1
            payload = {"data": [{"index": index, "embedding": [1, 0, 0]} for index, _ in enumerate(body["input"])]}
        else:
            type(self).rerank_calls += 1
            payload = {"results": [{"index": index, "relevance_score": .95 if "4173" in text else .1}
                                   for index, text in enumerate(body["documents"])]}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    entry = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist/windows/win-unpacked/resources/backend/ai-group-api.exe"
    server = h.ThreadingHTTPServer(("127.0.0.1", 0), RetrievalRecorder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="ai-group-kb-test-") as folder:
            with h.backend(folder, entry) as client:
                h.call(client, "PUT", "/api/memory/settings", {"enabled": False, "recall_history": False, "suggest_after_run": False})
                endpoint = f"http://127.0.0.1:{server.server_port}/v1"
                batch = h.call(client, "POST", "/api/models/connections/batch", {"provider_name": "Local recorder", "api_base": endpoint,
                    "api_key": "fixture-only", "models": [{"name": "Recorder", "model_name": "desktop-test"}, {"name": "Second", "model_name": "desktop-second"}]})
                assert len(batch["ids"]) == 2
                model = batch["ids"][0]
                for kind in ("embedding", "rerank"):
                    h.call(client, "POST", f"/api/{kind}/configs", {"name": "Local " + kind, "provider": "openai", "model_name": "fixture-" + kind,
                        "api_base": endpoint, "api_key": "fixture-only", **({"dimension": 3} if kind == "embedding" else {})})
                kb = h.call(client, "POST", "/api/knowledge/bases", {"name": "Isolated documents"})["id"]
                uploaded = client.post(f"/api/knowledge/bases/{kb}/upload", files={"file": ("facts.txt", b"The annual ceiling is 4173 yuan.", "text/plain")})
                assert uploaded.status_code == 202
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    docs = h.call(client, "GET", f"/api/knowledge/bases/{kb}/documents")["items"]
                    if docs and docs[0]["stage"] == "ready":
                        break
                    time.sleep(.1)
                assert docs[0]["embedding"]["status"] == "ready"
                question = "How much money may I spend?"
                found = h.call(client, "POST", "/api/search/", {"kb_ids": [kb], "question": question})
                assert found["total"] == 1 and found["method"] == "hybrid" and found["rerank"]["status"] == "applied"
                project = h.call(client, "POST", "/api/projects", {"name": "Scoped project", "knowledge_base_ids": [kb]})["id"]
                scoped = h.session(client, project, model)
                _, run, payload = h.chat(client, scoped, model, question)
                assert "annual ceiling is 4173" in payload and "<external_evidence>" in payload
                assert run["context_snapshot"]["document_retrieval"]["rerank"]["status"] == "applied"
                assert not run["context_snapshot"]["memory_enabled"]
                independent = h.session(client, None, model)
                _, run, payload = h.chat(client, independent, model, question)
                assert "4173" not in payload and not run["context_snapshot"]["documents"]
            with h.backend(folder, entry) as client:
                scoped = h.session(client, project, model)
                _, run, payload = h.chat(client, scoped, model, question)
                assert "annual ceiling is 4173" in payload and len(run["context_snapshot"]["documents"]) == 1
                h.call(client, "POST", f"/api/knowledge/bases/{kb}/toggle")
                scoped = h.session(client, project, model)
                _, run, payload = h.chat(client, scoped, model, question)
                assert "4173" not in payload and not run["context_snapshot"]["documents"]
        assert RetrievalRecorder.embedding_calls == 4 and RetrievalRecorder.rerank_calls == 3
        print("PASS: packaged batch setup, indexing, semantic retrieval, reranking, model input, project scope and restart")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
