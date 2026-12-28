"""Verify memory migration and persistence across restarts."""
import importlib.util
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading

spec = importlib.util.spec_from_file_location("memory_restart", Path(__file__).with_name("memory-restart.py"))
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)


def main():
    entry = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else harness.DESKTOP_ENTRY
    server = harness.ThreadingHTTPServer(("127.0.0.1", 0), harness.ModelRecorder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    call = harness.call
    try:
        with tempfile.TemporaryDirectory(prefix="ai-group-auto-memory-") as folder:
            # Older workspaces disabled automatic memory by default.
            with closing(sqlite3.connect(str(Path(folder) / "workspace.db"))) as db:
                db.execute("CREATE TABLE memory_settings (id VARCHAR(36) PRIMARY KEY, enabled BOOLEAN NOT NULL, recall_history BOOLEAN NOT NULL, suggest_after_run BOOLEAN NOT NULL)")
                db.execute("INSERT INTO memory_settings VALUES ('default', 1, 1, 0)")
                db.execute("PRAGMA user_version=1")
                db.commit()
            with harness.backend(folder, entry) as client:
                assert call(client, "GET", "/api/memory/settings")["suggest_after_run"]
                endpoint = f"http://127.0.0.1:{server.server_port}/v1"
                provider = call(client, "POST", "/api/models/providers", {"name": "Ollama", "api_base": endpoint})
                model = call(client, "POST", "/api/models/configs", {"name": "Automatic memory recorder", "model_name": "desktop-test",
                    "provider_id": provider["id"], "api_base": endpoint, "api_key": "", "enabled": True})["id"]
                project = call(client, "POST", "/api/projects", {"name": "自动记忆验证"})["id"]
                first = harness.session(client, project, model)
                _, run, _ = harness.chat(client, first, model, "我的长期学习预算为 6820 元。")
                assert run["stats"]["memory_saved"] == 1, run["stats"]
                item = call(client, "GET", f"/api/memory/items?scope_key={project}")["items"][0]
                assert item["status"] == "confirmed" and item["origin"] == "automatic"
                assert item["sources"][0]["quote"] == "我的长期学习预算为 6820 元。"
            with harness.backend(folder, entry) as client:
                second = harness.session(client, project, model)
                _, run, prompt = harness.chat(client, second, model, "RESTART_RECALL")
                assert "6820" in prompt and run["context_snapshot"]["core_memories"][0]["id"] == item["id"]
                call(client, "PUT", "/api/memory/settings", {"enabled": True, "recall_history": True, "suggest_after_run": False})
                call(client, "DELETE", f"/api/memory/items/{item['id']}?expected_version=1")
                assert call(client, "POST", "/api/memory/extract", {"session_id": first, "model_id": model})["items"] == []
            with harness.backend(folder, entry) as client:
                assert not call(client, "GET", "/api/memory/settings")["suggest_after_run"]
                third = harness.session(client, project, model)
                _, run, prompt = harness.chat(client, third, model, "RESTART_FORGET")
                assert run["context_snapshot"]["core_memories"] == []
                assert "memory_extraction" not in run["stats"]
            with closing(sqlite3.connect(str(Path(folder) / "workspace.db"))) as db:
                assert db.execute("PRAGMA user_version").fetchone()[0] == (5 if sys.platform == "win32" else 4)
            print("PASS: desktop legacy upgrade, automatic recording, restart recall, forgetting and persistent opt-out")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
