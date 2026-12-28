"""Check file parsing and persistence in a fresh desktop workspace."""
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
from io import BytesIO

import httpx
from docx import Document as WordDocument
from openpyxl import Workbook
from pptx import Presentation

root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(root / "packages/engine/tests"))
from pdf_fixture import make_pdf, text_at

binary = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else root / "dist/windows/win-unpacked/resources/backend/ai-group-api.exe"
token = secrets.token_hex(32)


def start(folder):
    env = {**os.environ, "AI_GROUP_DESKTOP_DATA": str(folder), "AI_GROUP_DESKTOP_TOKEN": token,
           "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    command = [str(binary)] if binary.suffix == ".exe" else [sys.executable, str(binary)]
    process = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    lines = queue.Queue()
    errors = []
    def output():
        for line in process.stdout:
            if line.startswith("AI_GROUP_READY "):
                lines.put(json.loads(line.removeprefix("AI_GROUP_READY "))["port"])
        lines.put(None)
    def error_output():
        for line in process.stderr:
            errors.append(line)
    threading.Thread(target=output, daemon=True).start()
    threading.Thread(target=error_output, daemon=True).start()
    try:
        port = lines.get(timeout=65)
        if not port:
            process.wait(timeout=3)
            raise RuntimeError("Backend exited: " + "".join(errors)[-7000:])
    except Exception:
        process.kill()
        raise
    return process, httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"x-ai-group-desktop": token}, timeout=60, follow_redirects=True, trust_env=False)


def stop(process, client):
    client.close()
    process.stdin.close()
    try:
        process.wait(timeout=12)
    except subprocess.TimeoutExpired:
        process.kill()
        raise AssertionError("Backend did not exit when its parent pipe closed")
    assert process.returncode == 0


with tempfile.TemporaryDirectory(prefix="ai-group-desktop-test-") as folder:
    process, client = start(folder)
    try:
        assert httpx.get(str(client.base_url).rstrip("/") + "/health", trust_env=False).status_code == 401
        assert client.get("/health", headers={"Origin": "https://example.com"}).status_code == 403
        assert client.get("/health").json()["database"] == "ready"
        limits = client.get("/api/research/budget").json()
        assert limits['enforce_limits'] is False and limits['max_output_tokens'] == 16384, limits
        assert limits["max_model_calls"] == 40, limits
        limits["max_model_calls"] = 24
        saved = client.put("/api/research/budget", json=limits)
        assert saved.status_code == 200 and saved.json() == limits, saved.text
        assert client.get("/api/models/configs").json()["items"] == []
        session = client.post("/api/sessions", json={"title": "桌面持久化验证", "model_ids": []})
        assert session.status_code == 201, session.text
        session_id = session.json()["id"]
        knowledge = client.post("/api/knowledge/bases", json={"name": "桌面测试资料", "description": "本地测试"})
        assert knowledge.status_code == 201, knowledge.text
        kb_id = knowledge.json()["id"]
        uploaded = client.post(f"/api/knowledge/bases/{kb_id}/upload", files={"file": ("说明.txt", "课程费用为 4173 元。".encode(), "text/plain")})
        assert uploaded.status_code in (200, 201, 202), uploaded.text
        pdf = make_pdf([text_at("Desktop test course costs 4173 dollars.")])
        word = WordDocument()
        word.add_paragraph("Desktop test course costs 4173 dollars.")
        word_bytes = BytesIO()
        word.save(word_bytes)
        for filename, content, mime in [("course.pdf", pdf, "application/pdf"),
                ("course.docx", word_bytes.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]:
            response = client.post(f"/api/knowledge/bases/{kb_id}/upload", files={"file": (filename, content, mime)})
            assert response.status_code == 202, response.text
        spreadsheet = Workbook()
        spreadsheet.active.append(['Cost', 4173])
        sheet_bytes = BytesIO()
        spreadsheet.save(sheet_bytes)
        spreadsheet.close()
        presentation = Presentation()
        presentation.slides.add_slide(presentation.slide_layouts[0]).shapes.title.text = 'Cost 4173'
        slide_bytes = BytesIO()
        presentation.save(slide_bytes)
        for name, data in [('cost.xlsx', sheet_bytes.getvalue()), ('cost.pptx', slide_bytes.getvalue()),
                           ('cost.rtf', br'{\rtf1\ansi Cost 4173}'),
                           ('long.md', ('Evidence 4173\n' * 15000).encode())]:
            print('Checking bundled attachment parser:', name, flush=True)
            response = client.post('/api/attachments', files={'file': (name, data)})
            assert response.status_code == 201, (name, response.text)
            preview = client.get('/api/attachments/' + response.json()['id']).json()
            assert '4173' in preview['text']
        print('PASS: bundled XLSX/PPTX/RTF parsers and long attachments without token rejection')
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            docs = client.get(f"/api/knowledge/bases/{kb_id}/documents").json()["items"]
            if len(docs) == 3 and all(item["stage"] == "ready" for item in docs):
                break
            assert not any(item["stage"] == "failed" for item in docs), docs
            time.sleep(.2)
        else:
            raise AssertionError("Document parsing did not finish: " + str(docs))
        print("PASS: empty workspace, private API authentication, session and TXT/PDF/DOCX indexing")
    finally:
        stop(process, client)
    process, client = start(folder)
    try:
        sessions = client.get("/api/sessions").json()["items"]
        assert any(item["id"] == session_id and item["title"] == "桌面持久化验证" for item in sessions)
        assert client.get("/api/research/budget").json() == limits
        print("PASS: bundled backend restarts with saved sessions and budget settings and exits cleanly")
    finally:
        stop(process, client)
