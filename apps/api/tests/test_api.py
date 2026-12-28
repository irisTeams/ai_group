"""Verify the service launcher without connecting to any database."""
import asyncio
from contextlib import chdir
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[3]
API = ROOT / "apps/api"
sys.path.insert(0, str(ROOT / "packages/engine"))

from app.core.environment import load_service_env


class ApiEntryTests(unittest.TestCase):
    def test_launcher_leaves_app_creation_to_uvicorn_including_windows_spawn(self):
        with patch.dict(os.environ, {"AI_GROUP_SKIP_ENV": "1", "DEBUG": "false"}), \
                patch.dict(sys.modules, {"app.main": None}), patch("uvicorn.run") as launch, chdir(API):
            runpy.run_path(str(API / "main.py"), run_name="__main__")
            runpy.run_path(str(API / "main.py"), run_name="__mp_main__")
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args, ("app.main:create_app",))
        self.assertTrue(launch.call_args.kwargs["factory"])

    def test_service_configuration_preserves_process_and_file_precedence(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"DB_PORT": "3310"}, clear=True):
            primary = Path(tmp) / "local"
            secondary = Path(tmp) / "fallback"
            primary.write_text('export DB_HOST="127.0.0.1"\nDB_PORT=3306\n', encoding="utf-8-sig")
            secondary.write_text("DB_HOST=localhost\nDB_NAME='fixture'\n", encoding="utf8")
            load_service_env(primary, secondary)
            self.assertEqual(os.environ["DB_HOST"], "127.0.0.1")
            self.assertEqual(os.environ["DB_PORT"], "3310")
            self.assertEqual(os.environ["DB_NAME"], "fixture")

    def test_isolated_workspaces_ignore_service_files(self):
        for setting in ("AI_GROUP_DESKTOP_DATA", "AI_GROUP_SKIP_ENV"):
            with self.subTest(setting=setting), patch.dict(os.environ, {setting: "1"}, clear=True), \
                    patch.object(Path, "is_file", side_effect=AssertionError("unexpected configuration access")):
                load_service_env(Path("unused"))

    def test_upload_driver_can_encode_binary_document_bytes_without_a_server(self):
        import aiomysql

        async def encode():
            connection = aiomysql.Connection()
            try:
                return connection.escape(b"\x00\xffsample")
            finally:
                connection.close()

        self.assertIn("sample", asyncio.run(encode()))

    def test_direct_import_exposes_service_routes_and_escapes_special_characters(self):
        with patch.dict(os.environ, {"AI_GROUP_SKIP_ENV": "1", "DEBUG": "false"}):
            os.environ.pop("AI_GROUP_DESKTOP_DATA", None)
            entry = runpy.run_path(str(API / "main.py"))
            settings = entry["settings"]
            self.assertIn("/health", [route.path for route in entry["app"].routes])
            with patch.object(settings, "DB_USER", "test user"), \
                    patch.object(settings, "DB_PASSWORD", "a/b +c@d#%?&"):
                for url in (settings.DATABASE_URL, settings.DATABASE_URL_SYNC):
                    parsed = make_url(url)
                    self.assertEqual(parsed.username, "test user")
                    self.assertEqual(parsed.password, "a/b +c@d#%?&")
                    self.assertEqual(parsed.get_backend_name(), "mysql")
