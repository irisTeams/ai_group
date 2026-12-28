"""Exercise the source or packaged Web launcher using only temporary local workspaces."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import httpx

repository = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(repository / "packages/engine"))
from app.core.workspace import active_workspace, workspace_lock


def ready_port(text: str) -> int:
    lines = [line.removeprefix("AI_GROUP_WEB_READY ") for line in text.splitlines() if line.startswith("AI_GROUP_WEB_READY ")]
    assert len(lines) == 1
    return json.loads(lines[0])["port"]


def exercise(entry: Path, root: Path) -> None:
    command = [str(entry)] if entry.suffix == ".exe" else [sys.executable, "-B", str(entry)]
    command.append("--no-browser")
    folder = root / "中文工作区 100% #&"
    explicit = ["--data-dir", str(folder)]
    other, desktop = root / "other", root / "desktop"
    env = {**os.environ, "AI_GROUP_WEB_DATA": str(other), "AI_GROUP_DESKTOP_DATA": str(desktop),
           "AI_GROUP_DESKTOP_TOKEN": "PRIVATE_TEST" * 4, "PYTHONUTF8": "1"}
    options = dict(cwd=root, env=env, stdin=subprocess.DEVNULL,
                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)

    def invoke(args, expected=0):
        result = subprocess.run(command + args, **options, capture_output=True, text=True, encoding="utf8", timeout=75)
        assert result.returncode == expected, (result.returncode, expected)
        assert str(root) not in result.stdout + result.stderr
        assert "PRIVATE_TEST" not in result.stdout + result.stderr
        assert "Traceback" not in result.stderr
        return result.stdout + result.stderr

    @contextmanager
    def running():
        output = root / "console.log"
        with output.open("wb") as stream:
            process = subprocess.Popen(command + explicit + ["--port", "0"], **options, stdout=stream, stderr=stream)
            try:
                deadline = time.monotonic() + 70
                while process.poll() is None and time.monotonic() < deadline:
                    if b"AI_GROUP_WEB_READY " in output.read_bytes():
                        break
                    time.sleep(.1)
                text = output.read_text(encoding="utf8")
                port = ready_port(text)
                assert "PRIVATE_TEST" not in text and str(root) not in text
                assert f"http://127.0.0.1:{port}/" in text
                yield port
                invoke(explicit + ["--stop"])
                assert process.wait(timeout=15) == 0
                assert active_workspace(folder) is None
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=15)

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port_text = str(busy.getsockname()[1])
        assert port_text in invoke(explicit + ["--port", port_text], 1)
        assert not (folder / "workspace.db").exists()
    with workspace_lock(folder):
        invoke(explicit, 22)
        invoke(explicit + ["--stop"])
        assert active_workspace(folder) == {"owner": "desktop"}

    with running() as port:
        first = active_workspace(folder)
        assert first["owner"] == "web" and first["port"] == port
        assert ready_port(invoke(explicit + ["--port", "0"])) == port
        invoke(["--stop"])
        assert not other.exists() and not desktop.exists()
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
            assert client.get("/health").status_code == 401
            assert client.get("/").status_code == 200
            assert client.get("/health").json()["database"] == "ready"
            response = client.post("/api/sessions/", json={"title": "本地重启测试", "model_ids": []})
            assert response.status_code == 201, response.status_code
            session = response.json()["id"]
    invoke(explicit + ["--stop"])
    assert (folder / "workspace.db").is_file()
    # A stale signal from the previous instance must not stop a new owner.
    (folder / (".ai-group-web-stop-" + first["instance_id"])).touch()
    with running() as port:
        assert active_workspace(folder)["instance_id"] != first["instance_id"]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
            assert client.get("/").status_code == 200
            assert client.get("/api/sessions/" + session).json()["title"] == "本地重启测试"

    other.mkdir()
    db = sqlite3.connect(other / "workspace.db")
    try:
        db.execute("PRAGMA user_version=999")
    finally:
        db.close()
    initial = (other / "workspace.db").read_bytes()
    assert "更新" in invoke(["--port", "0"], 23)
    assert (other / "workspace.db").read_bytes() == initial
    assert not desktop.exists() and not (root / "workspace.db").exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entry", type=Path, nargs="?", default=repository / "apps/web/main.py",
                        help="apps/web/main.py (default) or dist/windows/AI Group Web/AI Group Web.exe")
    target = parser.parse_args().entry.resolve()
    with TemporaryDirectory(prefix="ai-group-web-check-") as temp:
        exercise(target, Path(temp))
    print("PASS: Web CLI, port conflict, desktop isolation, verified reuse, owner-only stop, restart and future schema")
