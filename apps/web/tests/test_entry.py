"""Use disposable directories and loopback listeners only. No browser is launched."""
from contextlib import chdir, contextmanager, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ENGINE = ROOT / "packages/engine"
sys.path[:0] = [str(ROOT), str(ENGINE)]

from app.core.workspace import WorkspaceBusyError, active_workspace, workspace_lock
from apps.web import main as web


@contextmanager
def listener(instance_id: str, *, redirect: bool = False):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302 if redirect else 200)
            if redirect:
                self.send_header("Location", "/not-the-instance")
            self.end_headers()
            if self.path == "/_instance" and "Cookie" not in self.headers:
                self.wfile.write(json.dumps({"instance_id": instance_id}).encode())

        def log_message(self, *args):
            pass

    with HTTPServer((web.HOST, 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=2)


class TestWebEntry(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="ai-group-web-unit-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root / "工作区 100% #&"

    def test_ready_signal_is_visible_to_launchers_only(self):
        console = io.StringIO()
        with patch.object(console, "isatty", return_value=True):
            url = web._announce(8765, output=console)
        self.assertIn(url, console.getvalue())
        self.assertIn("Ctrl+C", console.getvalue())
        self.assertNotIn("AI_GROUP_WEB_READY", console.getvalue())
        pipe = io.StringIO()
        self.assertEqual(web._announce(8765, reused=True, output=pipe), url)
        self.assertNotIn("Ctrl+C", pipe.getvalue())
        self.assertEqual(pipe.getvalue().count('AI_GROUP_WEB_READY {"port": 8765}'), 1)

    def test_desktop_owner_offers_the_shared_workspace_without_touching_its_service(self):
        errors = io.StringIO()
        with workspace_lock(self.folder), redirect_stderr(errors), patch.object(web, "_open_browser") as launch:
            self.assertEqual(web.main(["--data-dir", str(self.folder)]), 22)
            self.assertEqual(active_workspace(self.folder), {"owner": "desktop"})
        launch.assert_not_called()
        self.assertIn("在浏览器打开", errors.getvalue())
        self.assertNotIn(str(self.folder), errors.getvalue())

    def test_platform_data_defaults_are_distinct_from_desktop(self):
        with patch.dict(os.environ, {"APPDATA": str(self.root), "XDG_DATA_HOME": str(self.root)}):
            for platform in ("win32", "linux"):
                with self.subTest(platform=platform), patch.object(sys, "platform", platform):
                    self.assertEqual(web.default_folder(), self.root / "AI Group Web/workspace")
        with patch.object(sys, "platform", "darwin"), patch.object(Path, "home", return_value=self.root):
            self.assertEqual(web.default_folder(), self.root / "Library/Application Support/AI Group Web/workspace")

    def test_bundle_uses_its_frontend_and_token_tables_with_isolated_data(self):
        bundle = self.root / "测试程序"
        frontend = bundle / "frontend"
        frontend.mkdir(parents=True)
        self.folder.mkdir()
        with patch.dict(os.environ, {"AI_GROUP_DESKTOP_TOKEN": "private"}), chdir(self.root), \
                patch.object(sys, "_MEIPASS", str(bundle), create=True):
            with self.assertRaises(web.LaunchError):
                web._prepare(self.folder)
            (frontend / "index.html").write_text(
                '<script src="/app.js" type="module"></script><link rel="stylesheet" href="/theme.css">',
                encoding="utf8")
            with self.assertRaises(web.LaunchError):
                web._prepare(self.folder)
            (frontend / "app.js").write_text("export {}", encoding="utf8")
            (frontend / "theme.css").touch()
            with self.assertRaises(web.LaunchError):
                web._prepare(self.folder)
            (frontend / "theme.css").write_text("body{}", encoding="utf8")
            self.assertEqual(web._prepare(self.folder), frontend)
            self.assertEqual(Path.cwd(), self.folder)
            self.assertEqual(os.environ["AI_GROUP_DESKTOP_DATA"], str(self.folder))
            self.assertEqual(os.environ["TIKTOKEN_CACHE_DIR"], str(bundle / "token-cache"))
            self.assertNotIn("AI_GROUP_DESKTOP_TOKEN", os.environ)
            self.assertEqual(os.environ["DEBUG"], "false")

    def test_default_port_falls_back_but_explicit_port_is_respected(self):
        with web.local_listener(0) as first:
            host, port = first.getsockname()
            self.assertEqual(host, "127.0.0.1")
            with self.assertRaisesRegex(web.LaunchError, str(port)):
                web.local_listener(port)
            with patch.object(web, "DEFAULT_PORT", port), redirect_stdout(io.StringIO()):
                with web.local_listener(None) as second:
                    self.assertEqual(second.getsockname()[0], host)
                    self.assertNotEqual(second.getsockname()[1], port)

    def test_duplicate_requires_the_same_live_instance_and_never_signals_desktop(self):
        instance = "a" * 32
        with listener(instance) as port, workspace_lock(self.folder) as lease:
            lease.publish(port, instance)
            with patch.object(web, "_verified", side_effect=AssertionError("Contacted desktop")), redirect_stdout(io.StringIO()):
                self.assertIsNone(web.existing_web(self.folder))
                web.stop_web(self.folder)
            self.assertFalse(web._stop_file(self.folder, instance).exists())
            with self.assertRaises(WorkspaceBusyError), workspace_lock(self.folder, owner="web"):
                pass
        with workspace_lock(self.folder, owner="web") as lease, listener(instance) as port:
            lease.publish(port, instance)
            self.assertEqual(web.existing_web(self.folder), {"owner": "web", "port": port, "instance_id": instance})
            lease.publish(port, "b" * 32)
            with self.assertRaises(WorkspaceBusyError):
                web.stop_web(self.folder)
            self.assertFalse(web._stop_file(self.folder, "b" * 32).exists())
        with listener(instance, redirect=True) as port, workspace_lock(self.folder, owner="web") as lease:
            lease.publish(port, instance)
            with self.assertRaises(WorkspaceBusyError):
                web.existing_web(self.folder)

    def test_crash_releases_lock_and_stale_metadata_never_opens_a_new_listener(self):
        script = """import os, sys
from pathlib import Path
from app.core.workspace import workspace_lock
with workspace_lock(Path(sys.argv[1]), owner="web") as lease:
    lease.publish(int(sys.argv[2]), "c" * 32)
    os._exit(0)
"""
        with listener("c" * 32) as port:
            subprocess.run([sys.executable, "-B", "-c", script, str(self.folder), str(port)],
                           cwd=ENGINE, check=True, timeout=15)
            with patch.object(web, "_verified", side_effect=AssertionError("Contacted stale port")):
                self.assertIsNone(web.existing_web(self.folder))
            with workspace_lock(self.folder):
                self.assertEqual(active_workspace(self.folder), {"owner": "desktop"})
        self.assertIsNone(active_workspace(self.folder))

    def test_stop_without_workspace_creates_no_directories(self):
        with redirect_stdout(io.StringIO()), patch.dict(os.environ, {"AI_GROUP_WEB_DATA": str(self.folder)}):
            self.assertEqual(web.main(["--stop"]), 0)
            self.assertFalse(self.folder.exists())

    def test_lock_record_cannot_truncate_an_existing_data_file(self):
        self.folder.mkdir()
        data = self.folder / "workspace.db"
        data.write_bytes(b"important")
        os.link(data, self.folder / ".ai-group.lock")
        with self.assertRaises(PermissionError), workspace_lock(self.folder):
            pass
        self.assertEqual(data.read_bytes(), b"important")
